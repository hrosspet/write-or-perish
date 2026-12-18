"""The letter screen (first letters, COHORT_V1): Admin -> Cohorts ->
"A letter from prepared material" (docs/experiments/FIRST-LETTERS.md, "The
letter screen").

For one X handle the founder goes through these steps, each with a state
that survives a page reload (``LetterDraft.steps``):

1. find: whether the bucket holds prepared material for the handle, the
   Loore account with its X id, and whether anyone uses that account;
2. load: makes the account ready from the bucket (the admin's "Make
   ready", utils/prefill_bundle_load.start_admin_load), or opens one for
   the handle (the whitelist's function) when the bucket has nothing;
3. tweets: brings in the newest tweets (the admin's "Pre-fill from CA");
4. profile: updates the profile (the admin's "Build profile");
5. intentions: the same run as the admin's "Infer intentions" (utils/
   intentions_windows, #846, A.167): the account's writing read in
   windows by the model the profile's rule chooses (GPT-6 Luna for a
   public-only account), then one merge on the account's own model; the
   step names the run and follows it. On by default in "Run steps 2-6"
   (Peter 2026-12-07, once it read in windows for cents a person);
6. generate: the letter prompt (backend/prompts/first_letter.md) over the
   account's profile without its shadow map, its intentions when it has
   an inferred list, and its newest public tweets from the Community
   Archive, as ONE request to Opus 4.5 through the Anthropic Batch API;
   the beat task collects it (tasks/letter_drafts.py);
7. the founder reviews and edits the parsed draft (utils/letter_output);
8. submit: the invitation, made by the manual form's own code
   (routes/cohort.create_invitation).

The privacy rule (``source_refusal``): steps 2-6 read or change an
account only while it is public-only: nobody ever signed in to it, every
entry in it is a pre-filled public tweet, and nothing in it was written
or edited by a person. Any other account is someone's: nothing here
reads it, and its letter is written by hand in the manual form.

Every column of the draft that holds text is encrypted like the
invitation's letter; ``steps`` and ``chain`` hold states, ids, times and
plain sentences only.
"""
import hashlib
import logging
import os
import re
import secrets
from datetime import datetime, timedelta

from sqlalchemy import func, or_
from sqlalchemy.orm import aliased

from backend.extensions import db
from backend.models import (
    CohortInvitation, LetterDraft, Node, NodeVersion, User, UserArtifact,
    UserProfile, UserPrompt,
)

logger = logging.getLogger(__name__)

# ── Heuristics (named in docs/experiments/FIRST-LETTERS.md) ─────────────
# Peter, 2026-12-07: the letter is drafted by Opus 4.5 (internal id), as
# the drafts he reviewed were.
MODEL_ID = "claude-opus-4.5"
# The output allowance of the one request (Peter's runs used about 5,500
# to 5,800 tokens of it).
MAX_TOKENS = 12_000
# Peter, 2026-12-07: the prompt reads the newest 400 tweets.
TWEET_COUNT = 400
# Tweets per page of the archive's timeline (its documented maximum) and
# ids per lookup of the replied-to tweets.
TWEET_PAGE = 200
IDS_PER_LOOKUP = 100
# The price shown before a first run: the two runs Peter measured read
# about 77,000 and 91,000 tokens with 800 tweets, so about 50,000 with
# 400, and wrote about 5,500 to 5,800. Later runs show the last run's.
ESTIMATED_INPUT_TOKENS = 50_000
ESTIMATED_OUTPUT_TOKENS = 6_000
# A generation whose task never submitted its batch (a lost message, a
# killed worker) is failed after this long, so Generate again is offered.
SUBMIT_TIMEOUT = timedelta(minutes=30)
# A step whose task answers nothing for this long is failed (a Celery
# result is kept 24 hours, celery_app.result_expires).
STEP_TIMEOUT = timedelta(hours=25)
# A profile build that has not ended this long after its step started is
# failed, so the step can be started again and the other steps are free:
# a batch can take up to 24 hours, and a rebuild has at least two of
# them (the windows, then the merge).
PROFILE_STEP_TIMEOUT = timedelta(hours=48)

PROMPT_FILE = "first_letter.md"
REQUEST_TYPE = "letter_draft"

STEPS = ("load", "tweets", "profile", "intentions", "generate")
STEP_TITLES = {
    "find": "Find",
    "load": "Make the account ready",
    "tweets": "Bring in the newest tweets",
    "profile": "Update the profile",
    "intentions": "Infer intentions",
    "generate": "Generate the draft",
}

# ── Sentences ──────────────────────────────────────────────────────────
USED = ("Someone uses this account (it was signed in to, or holds writing, "
        "edits or settings of a person), so nothing here reads it. Write "
        "this letter by hand in \"Add an invitation\".")
NO_ACCOUNT = "There is no account for this handle yet: make it ready first."
SUBMITTED = "This letter was submitted; its invitation is below."
BUSY = "Wait until the step under way ends."
NO_OUTPUT = "There is no draft to submit yet."
GENERATING = ("A new draft is being generated. Submit once it has arrived "
              "(or failed).")
INFERRING = ("The intentions are being inferred. Submit once the step has "
             "ended (done or failed).")


class LetterError(Exception):
    """A refused request: a plain sentence, an HTTP status and a code."""

    def __init__(self, message, status=409, code="letter_refused"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


class LetterInputError(Exception):
    """The input for the model could not be assembled (a sentence)."""


def _now():
    return datetime.utcnow()


def _iso(value):
    from backend.utils.timefmt import iso_utc
    return iso_utc(value)


# ── The prompt ──────────────────────────────────────────────────────────

def prompt_path():
    from backend.utils.prompts import PROMPTS_DIR
    return os.path.join(PROMPTS_DIR, PROMPT_FILE)


def prompt_text():
    """The letter prompt. In git with the other prompts, and not on the
    Prompts page: it is not in utils/prompts.PROMPT_DEFAULTS, which the
    page and its routes list (Peter, 2026-12-07)."""
    with open(prompt_path(), encoding="utf-8") as f:
        return f.read()


def prompt_version():
    """The prompt's version: the SHA-256 of its file."""
    return hashlib.sha256(prompt_text().encode("utf-8")).hexdigest()


# ── The privacy rule ────────────────────────────────────────────────────

# A version of a person's own: an intentions version they saved or
# restored (utils/intentions_versions), a profile version they wrote.
PERSON_ARTIFACT_WRITERS = ("user", "manual", "revert")
PERSON_PROFILE_WRITERS = ("user", "revert")


def _signs_of_a_person(user):
    """Whether the account record shows a person: a sign-in or the terms
    on record (or an account older than that record), an X sign-in (only
    it sets twitter_handle), a connected X, an answer only a signed-in
    person gives."""
    from backend.utils.activity import sign_in_status
    return (sign_in_status(user) != "never"
            or bool(user.twitter_handle)
            or user.x_connected_at is not None
            or user.prefill_consent is not None
            or user.is_admin)


def _rows_of_a_person(user_id):
    """Whether rows only a person (or a conversation, which needs one)
    leaves exist for the account: a draft, a token, feedback, a poll
    answer, a to-do list, a connected X, a prompt of their own. The
    prompt version of a first reflection made ahead ("cohort",
    utils/first_reflection) is Loore's, not theirs."""
    from backend.models import (
        ApiToken, Draft, ExternalAccount, PollResponse, ShareDraft,
        UserFeedback, UserTodo)
    from backend.utils.cohort import LOORE_PROMPT_WRITERS
    for model in (Draft, ShareDraft, ApiToken, UserFeedback, PollResponse,
                  UserTodo, ExternalAccount):
        if db.session.query(model.id).filter(
                model.user_id == user_id).first() is not None:
            return True
    return db.session.query(UserPrompt.id).filter(
        UserPrompt.user_id == user_id,
        UserPrompt.generated_by.notin_(LOORE_PROMPT_WRITERS)
    ).first() is not None


def _made_ahead(user):
    """The first reflection threads made ahead in the account
    (cohort.made_ahead_node_ids): the founder's, not a person's."""
    from backend.utils.cohort import made_ahead_node_ids
    return made_ahead_node_ids(user)


def _writing_of_a_person(user_id, made_ahead=frozenset()):
    """Whether the account holds anything a person wrote or edited: an
    entry that is not a pre-filled public tweet (deleted ones included),
    an entry whose text was changed (a NodeVersion row), an entry of
    another account above or below one of its own, a profile version a
    person wrote, or an artifact that is not an inferred or prepared
    intentions list (or one edited in place). The nodes of a first
    reflection made ahead (*made_ahead*) are not entries of a person's;
    an edit of one still counts."""
    from backend.utils.privacy import PREFILL_PROVENANCES
    mine = or_(Node.user_id == user_id, Node.human_owner_id == user_id)
    entries = db.session.query(Node.id).filter(
        mine, func.coalesce(Node.provenance, "").notin_(PREFILL_PROVENANCES))
    if made_ahead:
        entries = entries.filter(Node.id.notin_(sorted(made_ahead)))
    if entries.first() is not None:
        return True
    if db.session.query(Node.id).join(
            NodeVersion, NodeVersion.node_id == Node.id).filter(
            mine).first() is not None:
        return True
    other = aliased(Node)
    owner = func.coalesce(other.human_owner_id, other.user_id)
    for join_on in (Node.parent_id == other.id, other.parent_id == Node.id):
        if db.session.query(Node.id).join(other, join_on).filter(
                mine, owner != user_id).first() is not None:
            return True
    if db.session.query(UserProfile.id).filter(
            UserProfile.user_id == user_id,
            UserProfile.generated_by.in_(PERSON_PROFILE_WRITERS)
    ).first() is not None:
        return True
    return db.session.query(UserArtifact.id).filter(
        UserArtifact.user_id == user_id,
        or_(UserArtifact.kind != "intentions",
            UserArtifact.generated_by.in_(PERSON_ARTIFACT_WRITERS),
            UserArtifact.updated_at.isnot(None))).first() is not None


def source_refusal(user):
    """Why the letter screen may not read or change *user*'s account, as
    (code, sentence), or None when it may: the account is public-only.

    Public-only here: nobody ever signed in to it (``_signs_of_a_person``,
    and no row only a person leaves, ``_rows_of_a_person``), it is not
    being deleted or purged, it allows AI and did not say no to its tweets,
    every entry in it is a pre-filled public tweet whose text nobody
    changed, and every profile and intentions version a model made
    (``_writing_of_a_person``).

    How it differs from profile_providers.writing_is_public_only: that
    one also requires ``profile_private_read`` to be unset, which a bundle
    load sets on every account it fills, and every profile row to record
    pre-filled tweets as its only source, which a bundle's rows need not;
    and it refuses any saved prompt version, which a profile build makes
    ("default" rows). This rule asks instead what a person may have done
    to the account, and refuses on every sign of one. The models that
    read such an account come from profile_providers.prepared_and_unused
    (Peter, 2026-12-14), which asks the same question more strictly (a
    setting a person chose, an accepted invitation or a purge on record
    count as use there too): an account this rule lets through but that
    one does not is read by its own provider's models. Metadata only:
    nothing is decrypted."""
    from backend.utils.hidden_rows import account_on_hold
    from backend.utils.privacy import prefill_refusal
    if user is None:
        return "no_account", NO_ACCOUNT
    if user.deleted_at is not None or account_on_hold(user.id):
        return "deleted", "The account is deleted or being deleted."
    from backend.utils.user_purge import active_job
    if active_job(user.id) is not None:
        return "used", USED
    if _signs_of_a_person(user) or _rows_of_a_person(user.id):
        return "used", USED
    refusal = prefill_refusal(user)
    if refusal is not None:
        return refusal
    if _writing_of_a_person(user.id, _made_ahead(user)):
        return "used", USED
    return None


def provider_refusal(user):
    """A sentence when the account's saved model is another provider's
    than the letter model's: a user's provider is never switched (Peter's
    rule), so its material does not go to Anthropic. None otherwise."""
    from flask import current_app
    supported = current_app.config.get("SUPPORTED_MODELS") or {}
    saved = getattr(user, "preferred_model", None)
    provider = (supported.get(saved) or {}).get("provider")
    if saved and provider and provider != "anthropic":
        return ("This account's saved model is another provider's, so its "
                "material is not sent to Anthropic. Write this letter by "
                "hand.")
    return None


# ── The model's input ───────────────────────────────────────────────────

def _heading_lines(lines, name):
    return [i for i, line in enumerate(lines)
            if line.lstrip().startswith("#") and name in line.upper()]


def profile_without_shadow(text):
    """The profile's surface and light parts: the part from its SHADOW
    MAP heading to the next map's heading (or its end) is left out.
    Raises LetterInputError when there is no SHADOW MAP heading, so a
    profile whose parts can't be told apart never goes out whole."""
    lines = (text or "").strip().split("\n")
    shadow = _heading_lines(lines, "SHADOW MAP")
    if not shadow:
        raise LetterInputError(
            "The profile has no SHADOW MAP heading, so its shadow part "
            "can't be left out. Update the profile first.")
    start = shadow[0]
    end = len(lines)
    for name in ("LIGHT MAP", "SURFACE MAP"):
        later = [i for i in _heading_lines(lines, name) if i > start]
        if later:
            end = min(end, later[0])
    kept = "\n".join(lines[:start]).rstrip() + "\n\n" + "\n".join(
        lines[end:]).lstrip()
    return kept.strip()


def current_profile_text(user_id):
    from backend.utils.profile_versions import current_profile_query
    profile = current_profile_query(user_id).first()
    return profile.get_content() if profile is not None else ""


def intentions_text(user_id):
    """The account's intentions list for the input, or None: its newest
    version, when a model made it (an inference run or a prepared one;
    source_refusal refuses any other kind)."""
    version = UserArtifact.latest_for(user_id, "intentions")
    if version is None:
        return None
    text = (version.get_content() or "").strip()
    return text or None


def _when(value):
    """"YYYY-MM-DD HH:MM" in UTC from the archive's time."""
    if not value:
        return "????-??-?? ??:??"
    text = str(value).replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return str(value)[:16].replace("T", " ")
    if dt.tzinfo is not None:
        from datetime import timezone
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.strftime("%Y-%m-%d %H:%M")


def _count(value):
    return "unknown" if value is None else str(value)


def render_tweets(account, tweets, parents):
    """The tweets as the prompt reads them: a header (name, Bio,
    Location, Website, the counts), then one line per tweet, newest
    first, "YYYY-MM-DD HH:MM | [reply to @x] [RT] text | likes N", each
    reply followed by the tweet it replied to, its lines indented as
    "    > "."""
    name = account.get("account_display_name") or account.get("username")
    out = [f"# @{account.get('username')} ({name})", "",
           f"Bio: {account.get('bio') or ''}".rstrip(),
           f"Location: {account.get('location') or ''}".rstrip(),
           f"Website: {account.get('website') or ''}".rstrip(),
           (f"Followers: {_count(account.get('num_followers'))} | "
            f"Following: {_count(account.get('num_following'))} | "
            f"Tweets in CA: {_count(account.get('num_tweets'))} | "
            f"Likes: {_count(account.get('num_likes'))}"),
           ""]
    for t in tweets:
        prefix = ""
        if t.get("reply_to_username"):
            prefix += f"[reply to @{t['reply_to_username']}] "
        text = t.get("full_text") or ""
        if t.get("retweeted_tweet_id") or t.get("is_retweet") \
                or text.startswith("RT @"):
            prefix += "[RT] "
        out.append(f"{_when(t.get('created_at'))} | {prefix}{text} | "
                   f"likes {t.get('favorite_count') or 0}")
        parent = parents.get(str(t.get("reply_to_tweet_id") or ""))
        if parent is not None:
            for line in (parent.get("full_text") or "").split("\n"):
                out.append(f"    > {line}".rstrip())
    return "\n".join(out).strip()


def _archive_call(what, call):
    """*call*'s answer, or LetterInputError with a sentence naming
    *what* failed (the archive's own sentence when it has one)."""
    from backend.utils import community_archive as ca
    try:
        return call()
    except ca.CommunityArchiveError as e:
        raise LetterInputError(str(e))
    except Exception as e:  # noqa: BLE001 - a sentence for the founder
        from backend.utils import soft_limit
        soft_limit.reraise(e)
        raise LetterInputError(
            f"{what} from the Community Archive failed ({type(e).__name__}).")


def _newest_tweets(x_id, count):
    from backend.utils import community_archive as ca
    tweets, cursor = [], None
    while len(tweets) < count:
        page, cursor = ca.v1_account_tweets_page(
            x_id, cursor=cursor, order="desc", limit=TWEET_PAGE)
        tweets.extend(page)
        if not cursor or not page:
            break
    return tweets[:count]


def _replied_to(tweets):
    """{id: tweet} of the tweets *tweets* replied to, IDS_PER_LOOKUP ids
    a lookup."""
    from backend.utils import community_archive as ca
    wanted = sorted({str(t["reply_to_tweet_id"]) for t in tweets
                     if t.get("reply_to_tweet_id")})
    parents = {}
    for i in range(0, len(wanted), IDS_PER_LOOKUP):
        ids = ",".join(wanted[i:i + IDS_PER_LOOKUP])
        for page in ca._v1_pages("/tweets", {"ids": ids}):
            for row in page:
                parents[str(row.get("tweet_id"))] = row
    return parents


def fetch_tweets(handle, x_id, count=TWEET_COUNT):
    """(account, newest tweets, {id: replied-to tweet}) from the Community
    Archive's API v1: the account by its exact username, which must hold
    *x_id*; its timeline newest first, up to *count*; the tweets they
    replied to, by id. Raises LetterInputError with a sentence."""
    from backend.utils import community_archive as ca
    rows = _archive_call("Looking up the account", lambda: ca._v1_get(
        "/accounts", {"usernames": handle}).get("data") or [])
    account = next((a for a in rows
                    if (a.get("username") or "").lower() == handle.lower()
                    and str(a.get("account_id")) == str(x_id)), None)
    if account is None:
        raise LetterInputError(
            f"@{handle} is not in the Community Archive under this "
            "account's X id.")
    tweets = _archive_call("Reading the tweets",
                           lambda: _newest_tweets(x_id, count))
    if not tweets:
        raise LetterInputError(
            f"The Community Archive has no tweets of @{handle}.")
    parents = _archive_call("Reading the replied-to tweets",
                            lambda: _replied_to(tweets))
    return account, tweets, parents


def build_input(user, handle):
    """The model's whole input, in the shape of Peter's build_input.py:
    the prompt; "# The person: @handle"; the intentions list (its
    headings two levels lower) or "There is no intentions list."; the
    profile's surface and light parts; the newest public tweets with the
    tweets they replied to. Returns (text, the archive's spelling of the
    handle). Raises LetterInputError."""
    if not user.twitter_id:
        raise LetterInputError("The account has no X id.")
    profile = current_profile_text(user.id)
    if not profile.strip():
        raise LetterInputError("The account has no profile yet. Update the "
                               "profile first.")
    profile = profile_without_shadow(profile)
    intentions = intentions_text(user.id)
    if intentions:
        intentions = re.sub(r"^(#+) ", lambda m: "##" + m.group(1) + " ",
                            intentions, flags=re.M)
        intent = "## Their intentions list\n\n" + intentions
    else:
        intent = "There is no intentions list."
    account, tweets, parents = fetch_tweets(handle, user.twitter_id)
    spelled = account.get("username") or handle
    text = (f"{prompt_text().rstrip()}\n\n"
            f"# The person: @{spelled}\n\n"
            f"{intent}\n\n"
            f"## The prepared profile (surface and light parts)\n\n"
            f"{profile}\n\n"
            f"## Their newest public tweets, with the tweets they replied "
            f"to\n\n"
            f"{render_tweets(account, tweets, parents)}\n")
    return text, spelled


# ── Drafts and their steps ──────────────────────────────────────────────

def clean_handle(raw):
    from backend.utils.cohort import handle_as_written
    handle = handle_as_written(raw if isinstance(raw, str) else "")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", handle):
        raise LetterError("Type an X handle (letters, digits and _).", 400,
                          "letter_handle")
    return handle


def _step(draft, name):
    return dict((draft.steps or {}).get(name) or {})


def fresh_steps(draft):
    """Read the draft's steps again and lock its row until the commit, so
    a step the background work wrote meanwhile (the beat, the steps'
    tasks) is not written back with an older copy. Call it right before
    changing ``steps``."""
    db.session.refresh(draft, ["steps"], with_for_update=True)


def _put_step(draft, name, **values):
    steps = dict(draft.steps or {})
    step = dict(steps.get(name) or {})
    step.update(values)
    steps[name] = step
    draft.steps = steps
    draft.updated_at = _now()
    return step


def _new_step(draft, name, state, **values):
    """A step started (or settled) now: its earlier run is forgotten."""
    steps = dict(draft.steps or {})
    steps[name] = {"state": state, "started_at": _iso(_now()), **values}
    if state in ("done", "skipped", "failed"):
        steps[name]["finished_at"] = steps[name]["started_at"]
    draft.steps = steps
    draft.updated_at = _now()
    return steps[name]


def _settle(draft, name, state, error=None, note=None):
    values = {"state": state, "finished_at": _iso(_now())}
    if error is not None:
        values["error"] = error[:500]
    if note is not None:
        values["note"] = note[:500]
    return _put_step(draft, name, **values)


def account_of(draft):
    if draft.x_id:
        user = User.query.filter_by(twitter_id=str(draft.x_id)).first()
        if user is not None:
            return user
    return db.session.get(User, draft.user_id) if draft.user_id else None


def _bundle_check(handle):
    """The bucket's answer for the handle (prefill_bundle_load.check),
    or {"error"} when bundles are off or storage can't be reached."""
    from backend.utils import prefill_bundles as pb
    if not pb.bundles_enabled():
        return {"error": "Prepared material is switched off here.",
                "code": "disabled"}
    from backend.utils.bundle_storage import StorageError
    from backend.utils.prefill_bundle_load import check
    try:
        return check(handle)
    except StorageError as e:
        return {"error": f"The bucket could not be read ({e}).",
                "code": "storage"}


def _archive_x_id(handle):
    """The handle's X id from the Community Archive (free), or (None,
    a sentence)."""
    from backend.utils.x_identity import XIdUnresolved, resolve_x_id
    try:
        resolved = resolve_x_id(handle, x_lookup=False)
    except XIdUnresolved as e:
        return None, e.message
    return resolved.x_id, None


def find(draft):
    """Step 1: what the bucket holds for the handle (counts and dates),
    the account with its X id, whether anyone signed in to it and whether
    it is public-only. Stores the answer on the draft (metadata only)."""
    from backend.utils.activity import sign_in_status
    check = _bundle_check(draft.handle or draft.x_handle)
    bundle = None
    if check.get("bundle"):
        b = check["bundle"]
        bundle = {k: b.get(k) for k in (
            "handle", "exported_at", "oldest_entry_at", "newest_entry_at",
            "counts", "final_generated_by", "intentions_generated_by")}
    x_id = check.get("x_id") if check.get("bundle") else None
    archive_note = None
    if not x_id:
        x_id, archive_note = _archive_x_id(draft.handle or draft.x_handle)
    if x_id:
        draft.x_id = str(x_id)
    if bundle and bundle.get("handle"):
        draft.handle = bundle["handle"]
    user = account_of(draft)
    account = None
    used = None
    if user is not None:
        draft.user_id = user.id
        account = {"user_id": user.id, "username": user.username,
                   "sign_in": sign_in_status(user),
                   "approved": bool(user.approved)}
        refusal = source_refusal(user)
        if refusal is not None:
            used = {"code": refusal[0], "message": refusal[1]}
    existing = CohortInvitation.query.filter_by(
        cohort_id=draft.cohort_id, x_handle=draft.x_handle).first()
    # The lookups above can take seconds, while a step's background work
    # writes its own step.
    fresh_steps(draft)
    _new_step(draft, "find", "done",
              bundle=bundle,
              bundle_error=None if bundle else check.get("error"),
              x_id=draft.x_id,
              archive_note=archive_note,
              account=account, used=used,
              invitation_id=existing.id if existing else None)
    db.session.commit()
    return draft


def get_or_create(cohort, raw_handle):
    handle = clean_handle(raw_handle)
    key = handle.lower()
    draft = LetterDraft.query.filter_by(cohort_id=cohort.id,
                                        x_handle=key).first()
    if draft is None:
        from sqlalchemy.exc import IntegrityError
        draft = LetterDraft(cohort_id=cohort.id, x_handle=key, handle=handle,
                            state="none", steps={}, created_at=_now(),
                            updated_at=_now())
        db.session.add(draft)
        try:
            db.session.commit()
        except IntegrityError:
            # Two Finds for one handle at once: the other made it.
            db.session.rollback()
            draft = LetterDraft.query.filter_by(cohort_id=cohort.id,
                                                x_handle=key).one()
    return draft


def _guard(draft, step):
    """The refusals every step 2-6 shares: a submitted letter, a step
    under way, the privacy rule. Returns the account (None only for
    the load, before the account exists)."""
    if draft.invitation_id:
        raise LetterError(SUBMITTED, 409, "letter_submitted")
    busy = [s for s in STEPS if s != step and state_of(draft, s) == "running"]
    if busy or (step != "generate" and state_of(draft, step) == "running"):
        raise LetterError(BUSY, 409, "letter_busy")
    user = account_of(draft)
    if user is None:
        if step == "load":
            return None
        raise LetterError(NO_ACCOUNT, 409, "letter_no_account")
    refusal = source_refusal(user)
    if refusal is not None:
        code, message = refusal
        if step == "load" and code == "used":
            return user
        raise LetterError(message, 409, f"letter_{code}")
    return user


# The steps' actions on the existing paths (stubbed in tests).

def _start_bundle_load(handle, admin_id):
    from backend.utils.prefill_bundle_load import start_admin_load
    # merge=False: step 4 builds the profile again right after, so a
    # merge of the bundle's windows would be a paid call nobody reads.
    return start_admin_load(handle, admin_id, force=False, merge=False)


def _open_account(handle, admin_id):
    from backend.routes.admin import whitelist_x_handle
    user, _resolved = whitelist_x_handle(handle, payer_id=admin_id)
    return user


def _start_tweets(user, handle):
    from backend.routes.admin import start_ca_prefill
    return start_ca_prefill(user, handle).id


def _start_profile(user):
    from backend.routes.admin import queue_profile_build
    body, _status = queue_profile_build(user)
    return body


def _start_intentions(draft, user):
    """The account's intentions run (utils/intentions_windows.start_run,
    the admin's own), named on the draft's step, which follows it. A run
    already under way for the account (started on the Users tab, or at the
    same moment) is the one the step follows: no second run starts."""
    from backend.utils import intentions_windows as iw
    try:
        run = iw.start_run(user, letter_draft_id=draft.id)
    except iw.Refused as e:
        db.session.rollback()
        if e.code != "intentions_running" or e.run is None:
            raise LetterError(str(e), 409, "letter_busy"
                              if e.code == "intentions_running"
                              else "letter_provider")
        run = e.run
    fresh_steps(draft)
    _new_step(draft, "intentions", "running", path=iw.PATH, run=run.id)
    db.session.commit()
    return run


def _dispatch_generation(draft_id, run_id):
    from backend.tasks.letter_drafts import generate_letter_draft
    generate_letter_draft.delay(draft_id, run_id)


def _task_state(task_id):
    """(state, info) of a Celery task: PENDING, STARTED, PROGRESS, RETRY,
    SUCCESS or FAILURE."""
    from backend.celery_app import celery
    result = celery.AsyncResult(task_id)
    return result.state, result.info


def start_load(draft, admin_id):
    """Step 2. Skipped for an account someone uses. From the bucket when
    it holds material for the handle (the admin's Make ready, without the
    paid merge); else an account opened for the handle, as the whitelist
    opens one; else, for an account that exists, nothing to do."""
    user = _guard(draft, "load")
    if user is not None and source_refusal(user) is not None:
        _new_step(draft, "load", "skipped", note=(
            "Skipped: someone uses this account, so its letter is written "
            "by hand."))
        db.session.commit()
        return draft
    find_step = _step(draft, "find")
    handle = draft.handle or draft.x_handle
    if find_step.get("bundle"):
        from backend.utils.bundle_storage import StorageError
        try:
            load, refusal = _start_bundle_load(draft.x_id or handle, admin_id)
        except StorageError as e:
            db.session.rollback()
            raise LetterError(f"The bucket could not be read ({e}).", 502,
                              "letter_storage")
        if refusal:
            code, message = refusal
            if code == "already_loaded":
                _new_step(draft, "load", "done", note=message)
            else:
                _new_step(draft, "load", "failed", error=message)
        else:
            draft.user_id = load.user_id
            _new_step(draft, "load", "running", load_id=load.id)
    elif user is None:
        from backend.routes.admin import WhitelistRefused
        try:
            user = _open_account(handle, admin_id)
        except WhitelistRefused as e:
            db.session.rollback()
            _new_step(draft, "load", "failed", error=e.body.get("error"))
            db.session.commit()
            return draft
        draft.user_id = user.id
        draft.x_id = user.twitter_id
        _new_step(draft, "load", "done", note=(
            "The bucket holds nothing for this handle: an account was "
            "opened for it, as the whitelist opens one. Bring in its "
            "tweets next."))
    else:
        _new_step(draft, "load", "skipped", note=(
            "The bucket holds nothing for this handle; the account is "
            "used as it is."))
    db.session.commit()
    return draft


def start_tweets(draft, admin_id=None):
    """Step 3: the admin's Pre-fill from CA, for the account."""
    user = _guard(draft, "tweets")
    task_id = _start_tweets(user, draft.handle or user.username)
    _new_step(draft, "tweets", "running", task_id=task_id)
    db.session.commit()
    return draft


def start_profile(draft, admin_id=None):
    """Step 4: the admin's Build profile (a from-scratch batch build); a
    batch step already in flight (a pre-fill's own update) is waited
    for instead."""
    user = _guard(draft, "profile")
    body = _start_profile(user)
    note = None if body.get("queued") else (
        "A profile build was already under way (the pre-fill starts one "
        "when enough is new); this step waits for it.")
    _new_step(draft, "profile", "running", note=note)
    db.session.commit()
    return draft


def start_intentions(draft, admin_id=None):
    """Step 5: the account's intentions run, read in windows and merged
    on the account's model (utils/intentions_windows, A.167), as the
    admin's Infer intentions starts it, with this screen's privacy rule
    on top (the run checks source_refusal too). The step names the run;
    the beat moves the run on and the step follows it."""
    user = _guard(draft, "intentions")
    _start_intentions(draft, user)
    return draft


def start_generate(draft, admin_id=None):
    """Step 6: queue the one request; tasks/letter_drafts submits it and
    the beat collects it. The draft shown so far stays until the new one
    arrives."""
    user = _guard(draft, "generate")
    if draft.state == "generating" and not _generation_stale(draft):
        raise LetterError(BUSY, 409, "letter_busy")
    refused = provider_refusal(user)
    if refused:
        raise LetterError(refused, 409, "letter_provider")
    draft.state = "generating"
    draft.run_id = secrets.token_hex(8)
    draft.requested_at = _now()
    draft.batch_id = None
    draft.custom_id = None
    draft.batch_submitted_at = None
    draft.error = None
    draft.updated_at = _now()
    db.session.commit()
    _dispatch_generation(draft.id, draft.run_id)
    return draft


STARTERS = {"load": start_load, "tweets": start_tweets,
            "profile": start_profile, "intentions": start_intentions,
            "generate": start_generate}


# ── Where each step is ──────────────────────────────────────────────────

LOAD_FAILED = {
    "failed": "the load failed", "refused": "the load was refused",
    "stopped": "the load stopped", "held": "the account is held",
}


def _refresh_load(draft, step):
    from backend.models import PrefillBundleLoad
    from backend.utils.prefill_bundle_load import ACTIVE
    load = db.session.get(PrefillBundleLoad, step.get("load_id") or 0)
    if load is None:
        return _settle(draft, "load", "failed", error="The load is gone.")
    if load.status in ACTIVE:
        return _put_step(draft, "load", done=load.nodes_done,
                         total=load.nodes_total)
    if load.status == "done":
        return _settle(draft, "load", "done", note=(
            f"Loaded {load.created_count or 0} entries "
            f"({load.skipped_count or 0} there already), "
            f"{load.profiles_count or 0} profile versions."))
    reason = LOAD_FAILED.get(load.status, load.status)
    return _settle(draft, "load", "failed",
                   error=f"{reason[0].upper()}{reason[1:]}"
                         f"{f' ({load.error})' if load.error else ''}.")


def _parse_time(value):
    """A naive UTC datetime from iso_utc's text, or None."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        from datetime import timezone
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _started(step):
    return _parse_time(step.get("started_at"))


def _timed_out(step):
    started = _started(step)
    return started is not None and _now() - started > STEP_TIMEOUT


def _refresh_task_step(draft, name, step):
    state, info = _task_state(step.get("task_id"))
    if state == "SUCCESS":
        note = None
        if name == "tweets" and isinstance(info, dict) \
                and info.get("created") is not None:
            note = f"{info['created']} new tweets brought in."
        return _settle(draft, name, "done", note=note)
    if state == "FAILURE":
        return _settle(draft, name, "failed",
                       error=str(info) if info else "The task failed.")
    if state == "PENDING" and _timed_out(step):
        return _settle(draft, name, "failed",
                       error="The task gave no answer for a day.")
    return step


def _chain_continues(user, latest):
    from backend.tasks.exports import should_continue_chain
    return should_continue_chain(user, latest)


def _refresh_profile(draft, step, user):
    """Done when no build is in flight and the account's current profile
    is a version saved since the step started and at rest (the rules of
    the Users tab's Profile column)."""
    from backend.utils import refusal_backoff as rb
    from backend.utils.profile_versions import current_profile_query
    if user is None:
        return _settle(draft, "profile", "failed", error=NO_ACCOUNT)
    if user.profile_seed_error:
        return _settle(draft, "profile", "failed", error=(
            f"The build could not start: {user.profile_seed_error}"))
    if user.profile_cap_held:
        return _settle(draft, "profile", "failed", error=(
            "The account's spend limit holds the build."))
    if user.profile_batch_pending or user.profile_needs_full_regen:
        return _profile_running(draft, step)
    latest = current_profile_query(user.id).first()
    since = _started(step)
    if latest is None or (since and latest.created_at
                          and latest.created_at < since):
        code = rb.policy_block_for(user.id, rb.PROFILE_REQUEST_TYPES)
        return _settle(draft, "profile", "failed", error=(
            f"The provider's filter blocked the build ({code})." if code
            else "The build ended without a new profile version."))
    at_rest = (latest.generation_type == "integration"
               or latest.parent_profile_id is None
               or (bool(latest.merged_profile_id)
                   and latest.generation_type == "initial"))
    if not at_rest or (latest.generation_type != "integration"
                       and _chain_continues(user, latest)):
        return _profile_running(draft, step)
    return _settle(draft, "profile", "done")


def _profile_running(draft, step):
    """The build is still under way, unless PROFILE_STEP_TIMEOUT has
    passed since the step started: then the step fails, so it can be
    started again and the other steps are free."""
    started = _started(step)
    if started is not None and _now() - started > PROFILE_STEP_TIMEOUT:
        hours = int(PROFILE_STEP_TIMEOUT.total_seconds() // 3600)
        return _settle(draft, "profile", "failed", error=(
            f"The profile build has not ended {hours} hours after it "
            "started. Update the profile again, or look at the account in "
            "Users."))
    return step


RUN_ENDINGS = {
    "kept": "A version a person saved is current, so it was kept and this "
            "run's list was not saved.",
    "cancelled": "The run was cancelled on the Users tab.",
}


def _refresh_intentions(draft, step, user):
    """The run the step names (utils/intentions_windows, A.167) is moved
    on by the beat alone, which makes the provider calls; the step follows
    its state: done with its note, or failed with its sentence. A step
    read in windows from before A.167 (its work on the draft) is ended
    with its batches dropped. A run of the earliest path (one call through
    the admin's task, started before #846): done when an inferred
    intentions version was saved since the step started; failed when the
    task failed, or the run ended without one."""
    from backend.models import ProfileBatchJob
    from backend.utils import intentions_windows as iw
    from backend.utils.intentions_versions import is_inferred
    if iw.is_windows_step(step):
        if iw.legacy_step(step):
            iw.drop_batches(step)
            _put_step(draft, "intentions", batches=[], merge=None)
            return _settle(draft, "intentions", "failed", error=iw.LEGACY)
        run = iw.run_of_step(step)
        if run is None:
            return _settle(draft, "intentions", "failed",
                           error="The run is gone.")
        if run.state == iw.RUNNING:
            return step
        details = run.details or {}
        if run.state == "done":
            return _settle(draft, "intentions", "done",
                           note=details.get("note"))
        return _settle(draft, "intentions", "failed", error=(
            details.get("error") or RUN_ENDINGS.get(run.state)
            or "The run ended without an intentions list."))
    if user is None:
        return _settle(draft, "intentions", "failed", error=NO_ACCOUNT)
    since = _started(step)
    latest = UserArtifact.latest_for(user.id, "intentions")
    if latest is not None and is_inferred(latest) and (
            since is None or (latest.created_at and latest.created_at >= since)):
        return _settle(draft, "intentions", "done")
    state, info = _task_state(step.get("task_id"))
    if state == "FAILURE":
        return _settle(draft, "intentions", "failed",
                       error=str(info) if info else "The task failed.")
    if state != "SUCCESS":
        if state == "PENDING" and _timed_out(step):
            return _settle(draft, "intentions", "failed",
                           error="The task gave no answer for a day.")
        return step
    for job in ProfileBatchJob.query.filter(
            ProfileBatchJob.submitted_at >= (since or datetime.min)).all():
        for item in job.items or []:
            if item.get("kind") != "intentions" \
                    or item.get("user_id") != user.id:
                continue
            if job.status == "pending":
                return step
            if item.get("gave_up"):
                return _settle(draft, "intentions", "failed",
                               error="The run gave up.")
    return _settle(draft, "intentions", "failed",
                   error="The run ended without an intentions list.")


def _generation_stale(draft):
    return (draft.state == "generating" and not draft.batch_id
            and draft.requested_at is not None
            and _now() - draft.requested_at > SUBMIT_TIMEOUT)


def state_of(draft, name):
    """A step's state: "none", "running", "done", "skipped" or "failed"."""
    if name == "generate":
        return {"generating": "running", "ready": "done",
                "failed": "failed"}.get(draft.state, "none")
    return _step(draft, name).get("state") or "none"


def refresh(draft, admin_id=None, start_next=True):
    """Bring every running step up to date from the records it started
    (the load's row, the task's state, the account's profile and
    intentions), then move "Run steps 2-6" on (advance_chain). Commits
    when anything changed. Reads metadata only."""
    user = account_of(draft)
    before = (dict(draft.steps or {}), draft.state, draft.chain)
    for name in ("load", "tweets", "profile", "intentions"):
        step = _step(draft, name)
        if step.get("state") != "running":
            continue
        try:
            if name == "load":
                _refresh_load(draft, step)
            elif name == "tweets":
                _refresh_task_step(draft, name, step)
            elif name == "profile":
                _refresh_profile(draft, step, user)
            else:
                _refresh_intentions(draft, step, user)
        except Exception:  # noqa: BLE001 - the next look tries again
            logger.exception("Letter draft %s: step %s not refreshed",
                             draft.id, name)
    if _generation_stale(draft):
        draft.state = "failed"
        draft.error = ("The request never went out (the task did not run). "
                       "Generate again.")
    advance_chain(draft, admin_id, start_next=start_next)
    if (dict(draft.steps or {}), draft.state, draft.chain) != before:
        db.session.commit()
    return draft


# ── Run steps 2-6 ───────────────────────────────────────────────────────

def start_chain(draft, admin_id, intentions=True):
    """"Run steps 2-6": each step starts when the one before it is done or
    skipped; a failure stops the chain with its sentence. The steps are
    the same calls as their own buttons. Intentions unless left out (on
    by default, Peter 2026-12-07)."""
    if draft.invitation_id:
        raise LetterError(SUBMITTED, 409, "letter_submitted")
    if any(state_of(draft, s) == "running" for s in STEPS):
        raise LetterError(BUSY, 409, "letter_busy")
    steps = [s for s in STEPS if s != "intentions" or intentions]
    draft.chain = {"steps": steps, "at": 0, "started": False,
                   "intentions": bool(intentions), "error": None,
                   "done": False, "started_at": _iso(_now()),
                   "admin_id": admin_id}
    db.session.commit()
    advance_chain(draft, admin_id)
    db.session.commit()
    return draft


def stop_chain(draft):
    if draft.chain and not draft.chain.get("done"):
        chain = dict(draft.chain)
        chain.update(done=True, error="Stopped.")
        draft.chain = chain
        db.session.commit()
    return draft


def _start_in_chain(draft, name, admin_id):
    """Start one step of the chain; a refusal or an error is its
    sentence, None when it started."""
    try:
        STARTERS[name](draft, admin_id)
    except LetterError as e:
        db.session.rollback()
        return e.message
    except Exception as e:  # noqa: BLE001 - the chain stops and says so
        from backend.utils import soft_limit
        soft_limit.reraise(e)
        db.session.rollback()
        logger.exception("Letter draft %s: %s did not start", draft.id,
                         name)
        return f"it did not start ({type(e).__name__})."
    return None


def advance_chain(draft, admin_id=None, start_next=True):
    """Move "Run steps 2-6" on: past each step that is done or skipped,
    stopping at one that runs or failed. ``start_next`` False (a page's
    request) records where the chain is without starting the next step,
    which the beat then starts: one place starts steps, so two requests
    at once never start one twice."""
    chain = dict(draft.chain or {})
    if not chain or chain.get("done"):
        return
    admin_id = admin_id or chain.get("admin_id")
    steps = chain.get("steps") or []
    for _ in range(len(steps) + 1):
        at = chain.get("at", 0)
        if at >= len(steps):
            chain["done"] = True
            break
        name = steps[at]
        if not chain.get("started"):
            if not start_next:
                break
            chain["started"] = True
            draft.chain = dict(chain)
            # The states brought up to date so far are kept whatever the
            # next step does.
            db.session.commit()
            refused = _start_in_chain(draft, name, admin_id)
            if refused:
                chain.update(done=True,
                             error=f"{STEP_TITLES[name]}: {refused}")
                break
        state = state_of(draft, name)
        if state == "running":
            break
        if state in ("failed", "none"):
            error = (_step(draft, name).get("error") if name != "generate"
                     else draft.error) or "it did not start."
            chain.update(done=True, error=f"{STEP_TITLES[name]}: {error}")
            break
        chain.update(at=at + 1, started=False)
    draft.chain = chain


# ── The generation (tasks/letter_drafts.py) ─────────────────────────────

def _fail_generation(draft, sentence):
    draft.state = "failed"
    draft.error = sentence[:500]
    draft.updated_at = _now()
    db.session.commit()


def _anthropic_key():
    from flask import current_app
    from backend.utils.api_keys import get_api_keys_for_usage
    from backend.utils.llm_batch import apply_batch_key_override
    keys = apply_batch_key_override(
        get_api_keys_for_usage(current_app.config, "chat"),
        current_app.config)
    return keys.get("anthropic")


def _api_model():
    from flask import current_app
    cfg = (current_app.config.get("SUPPORTED_MODELS") or {}).get(MODEL_ID)
    return cfg["api_model"] if cfg else None


def submit_generation(draft_id, run_id):
    """The task's work: the privacy rule again, right before anything is
    read; the input; one batch. Returns a short status."""
    from backend.utils.llm_batch import anthropic_batch_submit_one
    draft = db.session.get(LetterDraft, draft_id)
    if draft is None or draft.run_id != run_id \
            or draft.state != "generating" or draft.batch_id:
        return "stale"
    user = account_of(draft)
    refusal = source_refusal(user)
    if refusal is not None:
        _fail_generation(draft, refusal[1])
        return "refused"
    refused = provider_refusal(user)
    if refused:
        _fail_generation(draft, refused)
        return "refused"
    key, api_model = _anthropic_key(), _api_model()
    if not key or not api_model:
        _fail_generation(draft, "No Anthropic key or no Opus 4.5 here.")
        return "no_key"
    try:
        text, spelled = build_input(user, draft.handle or draft.x_handle)
    except LetterInputError as e:
        _fail_generation(draft, str(e))
        return "no_input"
    messages = [{"role": "user", "content": text}]
    tokens, limit = _input_tokens(messages, key), input_limit()
    if tokens > limit:
        # Nothing is cut to make it fit: the founder decides what to do.
        _fail_generation(draft, (
            f"The input is about {tokens:,} tokens, more than the {limit:,} "
            f"Opus 4.5 can read with room for the letter. Nothing was "
            f"sent."))
        return "too_long"
    custom_id = f"letter-{draft.id}-{run_id}"
    try:
        batch_id = anthropic_batch_submit_one(
            key, custom_id, api_model, messages, MAX_TOKENS)
    except Exception as e:  # noqa: BLE001 - a sentence for the founder
        from backend.utils import soft_limit
        soft_limit.reraise(e)
        logger.exception("Letter draft %s: the batch was not submitted",
                         draft.id)
        _fail_generation(draft, f"The request was refused "
                                f"({type(e).__name__}).")
        return "submit_failed"
    draft.handle = spelled
    draft.user_id = user.id
    draft.batch_id = batch_id
    draft.custom_id = custom_id
    draft.batch_submitted_at = _now()
    draft.model_id = MODEL_ID
    draft.prompt_version = prompt_version()
    draft.updated_at = _now()
    # Registered with the draft (#693): the hourly sweep deletes it at
    # Anthropic once no draft waits for it (collected, or the draft
    # deleted), and cancels it first if it still runs then.
    from backend.utils import anthropic_batch_deletion
    anthropic_batch_deletion.register(
        "anthropic", batch_id, anthropic_batch_deletion.LETTER_SOURCE)
    db.session.commit()
    logger.info("Letter draft %s: batch %s submitted", draft.id, batch_id)
    return "submitted"


def input_limit():
    """The most input tokens one request may carry: Opus 4.5's context
    window less the output allowance."""
    from flask import current_app
    from backend.llm_providers import model_input_cap
    cfg = (current_app.config.get("SUPPORTED_MODELS") or {}).get(MODEL_ID)
    return model_input_cap(cfg, MAX_TOKENS, price_tier=False)


def _input_tokens(messages, key):
    """The input's tokens: Anthropic's count (free, exact), else the
    local estimate when the count can't be had."""
    from backend.llm_providers import LLMProvider
    from backend.utils.tokens import approximate_token_count
    try:
        counted = LLMProvider.count_tokens(MODEL_ID, messages,
                                           {"anthropic": key})
    except Exception as e:  # noqa: BLE001 - the estimate decides then
        from backend.utils import soft_limit
        soft_limit.reraise(e)
        counted = None
    if counted:
        return counted
    return approximate_token_count(messages[0]["content"])


def _delete_batch(batch_id):
    from backend.utils import anthropic_batch_deletion
    anthropic_batch_deletion.delete_now(
        [batch_id], anthropic_batch_deletion.LETTER_SOURCE)


def withdraw_batch(draft):
    """A batch still out for *draft* that nobody will collect (the draft
    is deleted): cancelled at Anthropic (best effort; an item that ran
    before is billed) and registered, so the hourly sweep deletes it.
    The draft forgets it. The batches of the intentions run its step
    names go the same way (intentions_windows.withdraw_draft). Returns
    whether there was one. The caller commits."""
    from backend.utils import anthropic_batch_deletion
    from backend.utils import intentions_windows
    from backend.utils.llm_batch import anthropic_batch_cancel_one
    had_intentions = intentions_windows.withdraw_draft(draft) > 0
    if not draft.batch_id:
        return had_intentions
    batch_id = draft.batch_id
    try:
        anthropic_batch_cancel_one(_anthropic_key(), batch_id)
    except Exception as e:  # noqa: BLE001 - the sweep cancels it then
        from backend.utils import soft_limit
        soft_limit.reraise(e)
        logger.warning("Letter draft %s: cancel of batch %s failed (%s)",
                       draft.id, batch_id, type(e).__name__)
    anthropic_batch_deletion.register(
        "anthropic", batch_id, anthropic_batch_deletion.PURGE_SOURCE)
    draft.batch_id = None
    if draft.state == "generating":
        draft.state = "failed"
        draft.error = "The request was withdrawn."
    return True


def collect_generation(draft):
    """The beat's look at one draft's batch: nothing while it runs; its
    output saved (encrypted, raw first, then parsed) with its cost on the
    invited person's account; a failure as a sentence. The founder's
    edits stay (his edit wins); the screen offers the newer draft."""
    from backend.models import APICostLog
    from backend.utils.cost import llm_cost_log_fields
    from backend.utils.letter_output import parse_output
    from backend.utils.llm_batch import (
        BatchItemFailed, anthropic_batch_collect_one)
    key = _anthropic_key()
    batch_id = draft.batch_id
    try:
        status, resp = anthropic_batch_collect_one(key, batch_id,
                                                   draft.custom_id)
    except BatchItemFailed as e:
        logger.warning("Letter draft %s: batch %s failed (%s)", draft.id,
                       batch_id, type(e).__name__)
        draft.batch_id = None
        _fail_generation(draft, "The provider did not write the draft "
                                "(the batch item failed). Generate again.")
        _delete_batch(batch_id)
        return "failed"
    if resp is None:
        return status
    raw = resp.get("content") or ""
    fields = llm_cost_log_fields(MODEL_ID, resp, batch=True)
    if draft.user_id is not None:
        db.session.add(APICostLog(
            user_id=draft.user_id, model_id=MODEL_ID,
            request_type=REQUEST_TYPE, request_ref=f"letter_draft:{draft.id}",
            **fields))
    draft.last_cost_microdollars = fields["cost_microdollars"]
    draft.cost_microdollars = (draft.cost_microdollars or 0) \
        + fields["cost_microdollars"]
    draft.input_tokens = fields["input_tokens"]
    draft.output_tokens = fields["output_tokens"]
    draft.batch_id = None
    draft.updated_at = _now()
    if resp.get("refused") or not raw.strip() or draft.invitation_id:
        # Not the draft: the draft's own raw output and parts stay as
        # they are, and this run's text is kept beside them.
        draft.set_unused_output(raw if raw.strip() else None)
        if draft.invitation_id:
            draft.state = "ready" if draft.get_raw_output() else "failed"
            draft.error = ("A run arrived after the letter was submitted; "
                           "its text is kept beside the draft.")
        else:
            draft.state = "failed"
            draft.error = ("The model declined to write the draft." if
                           resp.get("refused") else "The model wrote nothing.")
    else:
        draft.set_raw_output(raw)
        draft.set_parsed(parse_output(raw))
        draft.set_unused_output(None)
        draft.generated_at = _now()
        draft.state = "ready"
        draft.error = ("The output was cut off at the token limit; its end "
                       "may be missing." if resp.get("truncated") else None)
    db.session.commit()
    _delete_batch(batch_id)
    return "collected"


def drafts_at_work():
    """The drafts the beat looks at: a batch still out or an intentions
    step running (whatever else holds, even after Submit, so its batches
    are collected, its cost logged and the batches deleted, or the run
    ends at its timeout), a generation under way, a step running, or "Run
    steps 2-6" not done. One query."""
    from sqlalchemy.orm import defer
    intentions_state = LetterDraft.steps[("intentions", "state")].as_string()
    rows = LetterDraft.query.options(
        defer(LetterDraft.raw_output), defer(LetterDraft.parsed),
        defer(LetterDraft.edited), defer(LetterDraft.unused_output)).filter(
        or_(LetterDraft.invitation_id.is_(None),
            LetterDraft.batch_id.isnot(None),
            intentions_state == "running")).order_by(LetterDraft.id).all()
    out = []
    for d in rows:
        if d.batch_id or d.state == "generating" \
                or (d.chain and not d.chain.get("done")) \
                or any(state_of(d, s) == "running" for s in STEPS[:-1]):
            out.append(d)
    return out


def poll():
    """The beat's pass (tasks/letter_drafts.poll_letter_drafts): each
    draft at work is brought up to date and its batch collected; the
    intentions run its step names is moved on here too (the runs' own
    beat, tasks/intentions_windows, moves every run; one look at a time
    per run). Nothing while COHORT_V1 is off."""
    from backend.utils import intentions_windows
    from backend.utils.cohort import cohort_enabled
    if not cohort_enabled():
        return {"skipped": "off"}
    from backend.utils import soft_limit
    counts = {}
    # The ids read now: after a rollback a draft deleted meanwhile can no
    # longer tell its id, and one draft's failure must not end the pass.
    for draft_id, draft in [(d.id, d) for d in drafts_at_work()]:
        try:
            if draft.batch_id:
                outcome = collect_generation(draft)
                counts[outcome] = counts.get(outcome, 0) + 1
            run = intentions_windows.draft_running(draft)
            if run is not None:
                outcome = intentions_windows.advance(run)
                key = f"intentions_{outcome}"
                counts[key] = counts.get(key, 0) + 1
            refresh(draft)
        except Exception as e:  # noqa: BLE001 - the next pass tries again
            soft_limit.reraise(e)
            try:
                db.session.rollback()
            except Exception as again:  # noqa: BLE001 - the next draft
                soft_limit.reraise(again)
            logger.exception("Letter draft %s: poll failed", draft_id)
            counts["failed_looks"] = counts.get("failed_looks", 0) + 1
    return counts


# ── Review, edits and submit ───────────────────────────────────────────

EDIT_LIMITS = {"opening": 20_000, "public": 20_000, "covered": 20_000,
               "closing": 20_000}
QUESTION_LIMIT = 2_000


def _from_parse(parsed):
    if not parsed:
        return {"parts": {k: "" for k in EDIT_LIMITS}, "questions": [],
                "chosen": None}
    return {"parts": dict(parsed.get("parts") or {}),
            "questions": [q.get("text") or ""
                          for q in parsed.get("questions") or []],
            "chosen": parsed.get("pick")}


def current_text(draft):
    """What the founder sees and submits: his saved edits, else the
    parse of the newest output."""
    return draft.get_edited() or _from_parse(draft.get_parsed())


def draft_cards(draft, picture_url=None):
    """The preview cards of the links and notes in the draft's four parts
    as saved (utils/letter_assets.cards_for), for the founder's preview
    before the letter has an invitation and its code; nothing else of
    the server's table. Pictures as URLs with *picture_url*, else by
    file name. Reads the draft."""
    from flask import current_app
    from backend.utils import letter_assets as la
    texts = (list(current_text(draft)["parts"].values())
             if draft.get_raw_output() else [])
    return la.cards_for(la.preview_table(current_app.config), texts,
                        picture_url)


def save_first_message(draft, value):
    """The first message of the person's reflection as the founder wrote
    or edited it (utils/first_reflection drafts it into the same place)."""
    from backend.utils.first_reflection import MAX_FIRST_MESSAGE_CHARS
    if value is None:
        return
    if not isinstance(value, str):
        raise LetterError("first_message must be text.", 400, "letter_field")
    if len(value) > MAX_FIRST_MESSAGE_CHARS:
        raise LetterError(f"The first message can have up to "
                          f"{MAX_FIRST_MESSAGE_CHARS:,} characters.", 400,
                          "letter_field")
    if value.strip() != draft.get_first_message().strip():
        draft.set_first_message(value.strip())
        draft.first_message_at = _now()


def save_edits(draft, data):
    """The founder's edits: the four parts, the three questions and the
    one chosen (an index, or None for Loore's default question), and the
    first message. They win over any later parse or newer output until he
    drops them."""
    if draft.invitation_id:
        raise LetterError(SUBMITTED, 409, "letter_submitted")
    save_first_message(draft, data.get("first_message"))
    if not ({"parts", "questions", "chosen"} & set(data)):
        # Only the first message: the letter's edits stay as they are.
        draft.updated_at = _now()
        db.session.commit()
        return draft
    base = current_text(draft)
    parts = dict(base["parts"])
    for key, limit in EDIT_LIMITS.items():
        value = (data.get("parts") or {}).get(key, parts.get(key, ""))
        if not isinstance(value, str):
            raise LetterError(f"{key} must be text.", 400, "letter_field")
        if len(value) > limit:
            raise LetterError(f"{key} can have up to {limit:,} characters.",
                              400, "letter_field")
        parts[key] = value
    questions = data.get("questions", base["questions"])
    if not isinstance(questions, list) or len(questions) > 3 or not all(
            isinstance(q, str) and len(q) <= QUESTION_LIMIT
            for q in questions):
        raise LetterError("Up to three questions, each up to 2,000 "
                          "characters.", 400, "letter_field")
    chosen = data.get("chosen", base["chosen"])
    if chosen is not None and (isinstance(chosen, bool)
                               or not isinstance(chosen, int)
                               or not 0 <= chosen < len(questions)):
        raise LetterError("Choose one of the questions, or none.", 400,
                          "letter_field")
    draft.set_edited({"parts": parts, "questions": questions,
                      "chosen": chosen})
    draft.edited_at = _now()
    draft.updated_at = _now()
    db.session.commit()
    return draft


def drop_edits(draft):
    if draft.invitation_id:
        raise LetterError(SUBMITTED, 409, "letter_submitted")
    draft.set_edited(None)
    draft.edited_at = None
    draft.updated_at = _now()
    db.session.commit()
    return draft


def invitation_body(draft):
    """The manual form's fields from the draft as it stands: the opening,
    the public part, the private part (the covered part, a blank line,
    the closing) and the chosen question (none: Loore's default)."""
    text = current_text(draft)
    parts = text["parts"]
    private = "\n\n".join(p.strip() for p in (
        parts.get("covered") or "", parts.get("closing") or "") if p.strip())
    chosen = text.get("chosen")
    questions = text.get("questions") or []
    question = (questions[chosen] if chosen is not None
                and 0 <= chosen < len(questions) else "")
    return {
        "x_handle": draft.handle or draft.x_handle,
        "opening": parts.get("opening") or "",
        "letter": parts.get("public") or "",
        "letter_private": private,
        "first_question": question.strip(),
        "first_message": first_message_of(draft),
    }


def first_message_of(draft):
    """The draft's first message: the one saved, else the default with
    the person's handle (first_reflection.default_first_message), which
    the screen shows prefilled."""
    from backend.utils.first_reflection import default_first_message
    return (draft.get_first_message().strip()
            or default_first_message(draft.handle or draft.x_handle))


# ── Deleting ────────────────────────────────────────────────────────────

def delete_for_invitation(connection, invitation_id):
    connection.execute(LetterDraft.__table__.delete().where(
        LetterDraft.__table__.c.invitation_id == invitation_id))


def _install_invitation_hook():
    """A deleted invitation takes its draft with it (the draft holds what
    the model read from the person's public writing)."""
    from sqlalchemy import event

    @event.listens_for(CohortInvitation, "before_delete")
    def _drop_drafts(mapper, connection, target):
        delete_for_invitation(connection, target.id)


_install_invitation_hook()


# ── What the screen shows ───────────────────────────────────────────────

def price_estimate_usd(draft=None):
    """About what one generation costs: the last run's tokens, else
    ESTIMATED_INPUT_TOKENS and ESTIMATED_OUTPUT_TOKENS, at the batch
    price."""
    from backend.utils.cost import calculate_llm_cost_microdollars
    inp = (draft.input_tokens if draft is not None and draft.input_tokens
           else ESTIMATED_INPUT_TOKENS)
    out = (draft.output_tokens if draft is not None and draft.output_tokens
           else ESTIMATED_OUTPUT_TOKENS)
    return round(calculate_llm_cost_microdollars(
        MODEL_ID, inp, out, batch=True) / 1e6, 2)


def _usd(micro):
    return None if micro is None else round(micro / 1e6, 4)


def summary_json(draft):
    return {
        "id": draft.id, "x_handle": draft.x_handle,
        "handle": draft.handle or draft.x_handle,
        "state": draft.state,
        "submitted": bool(draft.invitation_id),
        "updated_at": _iso(draft.updated_at or draft.created_at),
    }


def draft_json(draft):
    """The screen's view of one draft. Steps carry states, times, ids and
    sentences; the draft's text is the founder's material (made only
    from a public-only account, source_refusal). The intentions step
    shows its state, times, sentences and its run's phase, models and
    cost, not batch ids or dates (intentions_windows.public_step)."""
    from backend.utils.intentions_windows import public_step
    steps = {name: _step(draft, name) for name in ("find",) + STEPS[:-1]}
    steps["intentions"] = public_step(steps["intentions"])
    gen = {
        "state": draft.state,
        "model": MODEL_ID,
        "prompt_version": draft.prompt_version,
        "requested_at": _iso(draft.requested_at),
        "submitted_at": _iso(draft.batch_submitted_at),
        "generated_at": _iso(draft.generated_at),
        "error": draft.error,
        "cost_usd": _usd(draft.last_cost_microdollars),
        "total_cost_usd": _usd(draft.cost_microdollars or 0),
        "estimate_usd": price_estimate_usd(draft),
        "input_tokens": draft.input_tokens,
        "output_tokens": draft.output_tokens,
        # The newest run's text when it did not become the draft (refused,
        # empty, or after Submit); the draft's own output is in review.
        "unused_output": draft.get_unused_output() or None,
    }
    # Once the invitation made from it is accepted, the first message is
    # the person's: the founder's screen answers none of it.
    accepted = False
    if draft.invitation_id:
        from backend.utils.cohort import is_claimed
        made = db.session.get(CohortInvitation, draft.invitation_id)
        accepted = made is not None and is_claimed(made)
    review = None
    raw = draft.get_raw_output()
    if raw:
        parsed = draft.get_parsed() or {}
        edited = draft.get_edited()
        text = current_text(draft)
        review = {
            "raw": raw,
            "letter_found": bool(parsed.get("letter_found")),
            "problems": parsed.get("problems") or [],
            "parts": text["parts"],
            "questions": text["questions"],
            "question_notes": [q.get("notes") or ""
                               for q in parsed.get("questions") or []],
            "chosen": text.get("chosen"),
            "model_pick": parsed.get("pick"),
            "pick_note": parsed.get("pick_note") or "",
            "sections": parsed.get("sections") or {},
            "edited_at": _iso(draft.edited_at),
            # A newer output came after the founder's edits: his stay,
            # and the screen offers the newer one.
            "newer_output": bool(edited and draft.generated_at
                                 and draft.edited_at
                                 and draft.generated_at > draft.edited_at),
            # The first message of the person's reflection (utils/
            # first_reflection): drafted here, or written by the founder.
            "first_message": ("" if accepted
                              else first_message_of(draft)),
            "first_message_at": _iso(draft.first_message_at),
        }
    invitation = None
    if draft.invitation_id:
        from backend.utils.cohort import invitation_state
        inv = db.session.get(CohortInvitation, draft.invitation_id)
        if inv is not None:
            invitation = {"id": inv.id, "link": f"/invitation/{inv.code}",
                          "state": invitation_state(inv)}
    user = account_of(draft)
    find_step = steps["find"]
    used = None
    if user is not None:
        refusal = source_refusal(user)
        if refusal is not None:
            used = {"code": refusal[0], "message": refusal[1]}
    return {
        **summary_json(draft),
        "x_id": draft.x_id,
        "account": ({"user_id": user.id, "username": user.username}
                    if user is not None else None),
        "used": used,
        "steps": steps,
        "find": find_step,
        "chain": draft.chain,
        "generation": gen,
        "review": review,
        # The newest "Draft it" for the first message, while it runs and
        # after (utils/first_reflection.job_json).
        "first_message_job": _first_message_job(draft),
        "invitation": invitation,
        "created_at": _iso(draft.created_at),
    }


def _first_message_job(draft):
    from backend.utils import first_reflection as fr
    job = fr.latest_job(draft.cohort_id, draft.id)
    return fr.job_json(job) if job is not None else None
