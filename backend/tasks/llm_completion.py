"""
Celery task for asynchronous LLM completion.
"""
import json
import math
import sys
import uuid
import re
import time
from collections import namedtuple
from celery import Task
try:
    from celery.exceptions import Retry, Reject, MaxRetriesExceededError
except ImportError:  # test fixtures stub `celery` with a bare module
    class Retry(Exception):  # noqa: N818 — mirrors celery's name
        """Stand-in so the task body's `except Retry` still parses."""

    class Reject(Exception):  # noqa: N818
        """Stand-in: celery raises it when a retry cannot be published."""

    class MaxRetriesExceededError(Exception):
        """Stand-in: celery raises it from retry() past max_retries."""
from celery.utils.log import get_task_logger
from datetime import datetime, timedelta, timezone

from backend.celery_app import celery, flask_app
from backend.models import (
    Node, User, UserProfile, UserRecentContext, UserTodo, APICostLog,
    UserArtifact, Draft,
    NodeContextArtifact, ExternalItem, BYLINE_SOURCES,
)
from backend.extensions import db
from backend.llm_providers import (
    LLMProvider, PromptTooLongError, DEFAULT_MAX_OUTPUT_TOKENS,
)
from backend.utils.tokens import (
    approximate_token_count, reduce_export_tokens, format_date_metadata,
)
from backend.utils.quotes import (
    resolve_quotes, has_quotes,
    resolve_ext_quotes, has_ext_quotes, find_ext_quote_ids,
    quotes_inside, reference_markers_kept, hold_ext_quotes, release_quotes,
    reference_id_from_name, reference_name,
    REFERENCE_LINE, REFERENCE_LINE_NAMED, ReferenceLines,
)
from backend.utils.node_split import NODE_CHAR_CAP
from backend.utils.session_helpers import (
    AGENTIC_PROMPT_KEYS, chain_has_agentic_prompt, chain_has_toolless_prompt,
    strip_agentic_prompts,
)
from backend.utils.timefmt import local_stamp, strip_edge_timestamps
from backend.utils.interrupted import was_stopped
from backend.utils.live_call_closing import ClosingReply, without_unwritten
from backend.utils.live_call_reply import (
    CALL_MODE, CallReply, CallStopped, call_effort, call_tools,
)
from backend.utils.live_call_text import (
    PROMISED_LINE, SILENCE_LINE, end_note, with_heard_line, without_marker,
)
from backend.utils import language_marks
from backend.utils.llm_stream import ReplyStream
from backend.utils import voice_timing
from backend.utils.api_keys import (
    chain_inputs, determine_api_key_type, get_api_keys_for_usage,
    ContextUsage, PayloadLicence,
)
from backend.utils.cost import llm_cost_log_fields
from backend.utils.error_privacy import UserMessageError
from backend.utils.cache_diagnostics import (
    ConversationCacheDiagnostics, system_prefix_hash,
)
from backend.utils.thread_size import (
    REFUSED_MARKER, assembled_prompt_size, prompt_chars as _prompt_chars,
    prompt_limit,
)
from backend.utils.llm_batch import (
    BatchItemFailed, BatchItemCancelled, BatchItemGone,
    BatchItemPolicyBlocked,
)
from backend.utils.ca_feed import (
    CA_CHAT_TURN_NOTE, CA_READ_AGAIN_TURN, CA_READ_OLDER_TURN,
    CA_TWEETS_CHAT_STUB, GLEAN_DAY_DONE_CODE, GLEAN_DAY_DONE_MESSAGE,
    GLEAN_TOO_LONG_FOR_MODEL_CODE, glean_too_long_for_model,
    FEED_AI_USAGE, READ_FURTHER_MARKER,
    FeedReplyError, count_dropped_picks, read_reply_ids, record_feed_render,
    ca_turn as _ca_turn,
    ArchiveNotReady, refs_from_render, render_read_reply_for_model,
    request_snapshot_refresh, seen_tweet_ids, gleaned_tweet_ids,
    glean_prompt_budget, glean_source_dir,
)
from backend.utils.tool_meta import (
    get_tool_meta_entry, update_tool_meta,
)
from backend.utils.issue_proposals import file_issues_for_tool
from backend.utils.tool_meta import strip_share_fences
from backend.utils.client_platform import CLIENT_MARKER
from backend.utils.text_edits import apply_text_edits
from backend.utils.artifact_versions import (
    artifact_diff, parse_version, stored_version, version_number,
)
from backend.utils.artifact_copies import ArtifactCopies, edit_stamp
from backend.utils.privacy import (
    AI_ALLOWED, CIRCLE_INPUT, account_allows_ai, chat_at_most,
    others_circle_writing, others_circle_writing_ids, pointers_may_exist,
)
from backend.utils.profile_providers import kept_from_embeddings
from backend.utils.proposals import is_own_live_proposal
from backend.utils.placeholders import (
    CA_TWEETS_PATTERN,
    USER_EXPORT_PATTERN,
    FirstThen,
    fill_placeholders,
    ca_tweets_denied_message,
    check_ca_tweets_options,
    parse_ca_tweets_days,
    parse_ca_tweets_scope,
    UserExportValidationError,
    export_budget_allowed,
    parse_placeholder_params,
    parse_days,
    parse_max_export_tokens,
    unrestricted_export_message,
    warn_unknown_user_export_keys,
)

logger = get_task_logger(__name__)

# See backend/utils/placeholders.py for USER_EXPORT_PATTERN and the
# {user_export} placeholder syntax/modifier reference.

# Placeholder for injecting user's AI-generated profile into messages
USER_PROFILE_PLACEHOLDER = "{user_profile}"
# Placeholder for injecting user's todo list into messages
USER_TODO_PLACEHOLDER = "{user_todo}"
# Placeholders for recent context (summary + raw data since last summary)
USER_RECENT_PLACEHOLDER = "{user_recent}"
USER_RECENT_RAW_PLACEHOLDER = "{user_recent_raw}"
# Placeholder for AI interaction preferences
USER_AI_PREFERENCES_PLACEHOLDER = "{user_ai_preferences}"
# Placeholders for user artifacts — LLM memory/scratchpad + index (#158)
USER_MEMORY_PLACEHOLDER = "{user_memory}"
USER_SCRATCHPAD_PLACEHOLDER = "{user_scratchpad}"
USER_INTENTIONS_PLACEHOLDER = "{user_intentions}"
# Flag-conditional guidance for Upload v1 (SHARE_V1) — placeholder, text,
# and gate live in backend.utils.share_guidance so the node display can
# mirror the substitution without importing this Celery module. Substituted
# identically in render_system_message AND the generation loop (both paths
# must stay byte-identical for the prompt cache; the gate is constant per
# user per environment, so each render is stable).
from backend.utils.share_guidance import (  # noqa: E402
    SHARE_GUIDANCE_PLACEHOLDER, introductions_for_user,
    render_share_guidance, share_enabled_for_user,
)
from backend.utils.external_guidance import (
    EXTERNAL_GUIDANCE_PLACEHOLDER, REFERENCES_DIGEST_KIND,
    REFERENCES_DIGEST_OFF_ERROR, archive_search_enabled,
    errands_offered, render_external_guidance,
    external_references_enabled_for_user,
    external_references_switch_on,
)


def _share_enabled_for_user(user_id):
    return share_enabled_for_user(flask_app.config, user_id)


def _external_references_for_user(user_id):
    """Whether semantic_search also returns the user's saved external
    references (Account "External references" toggle under the env
    killswitch, #329). Own-archive search has no per-user gate."""
    return external_references_enabled_for_user(flask_app.config, user_id)


def _digest_open_to_ai(user_id):
    """Whether the AI may list, read and write the Saved References Digest
    of *user_id*: their "External references" switch is on. The
    SEMANTIC_SEARCH_AGENTIC killswitch plays no part (it takes the search
    tools away, not the artifacts). The render variant carries it (`e`,
    and `k` while the killswitch is off)."""
    return external_references_switch_on(user_id)


def _digest_kept_from_ai(row, user_id):
    """Whether *row* is a version of the Saved References Digest while
    "External references" is off for *user_id*: the AI then neither reads
    nor writes it, and no answer shows its text."""
    return (row is not None and row.kind == REFERENCES_DIGEST_KIND
            and not _digest_open_to_ai(user_id))


def _external_guidance_for_user(user_id):
    return render_external_guidance(flask_app.config, user_id)


def _render_variant(user_id):
    """Key suffix for the #192 render cache: every gate that changes the
    rendered system text without touching the node — the env killswitch
    (a) and the per-user share (s) / external-references (e) toggles. A
    flip mid-thread then takes a fresh key instead of serving the stale
    render for up to the cache TTL (#329 caveat). The `a` bit matters on
    its own: "killswitch off" and "toggle off, killswitch on" both read
    e0 while rendering different text, so without it an emergency flip
    would keep serving the archive-search guidance for the TTL, telling
    the model to use a tool that left the list on the same restart.
    The `u` part is the account's AI-usage setting, which licenses the
    artifacts index (#326): it changes the verdict, not the text.
    The `d` part is when the user last deleted an artifact (#603): the
    artifacts index of a render stored before a delete still lists the
    artifact, so a delete takes a fresh key and the next turn renders
    the index without it. Absent until the user's first delete, so the
    keys of everyone else stay as they were. Both render paths (the
    generation loop and the pre-warm's render_system_message) compute
    the variant before they read the artifacts, so a render that still
    saw the artifact is never stored under a key from after the delete.
    The `x` part marks an account that has had an X API pre-fill (#689):
    its documents and index read as Chat, so a pre-fill after a render
    takes a fresh key. Absent for everyone else.
    The `g` part marks an account whose replies may offer an errand
    (A.240). Absent for everyone else.
    The `k` part is the "External references" switch while the killswitch
    is off, when `e` reads 0 whatever the switch says: the artifacts index
    lists the Saved References Digest by the switch alone
    (_digest_open_to_ai). Absent while the killswitch is on, so those
    keys stay as they were.
    The `i` part marks an account that has Introductions. Absent for
    everyone else."""
    from backend.utils.artifact_deletion import deletion_stamp
    from backend.utils.privacy import x_api_account
    deleted = deletion_stamp(user_id)
    archive = archive_search_enabled(flask_app.config)
    return (f"a{int(archive)}"
            f"u{_account_ai_usage(user_id)}"
            f"s{int(_share_enabled_for_user(user_id))}"
            f"e{int(_external_references_for_user(user_id))}"
            + (f"d{deleted}" if deleted else "")
            + ("x" if x_api_account(user_id) else "")
            + ("g" if errands_offered(flask_app.config, user_id) else "")
            + ("k" if not archive and _digest_open_to_ai(user_id) else "")
            + ("i" if introductions_for_user(flask_app.config, user_id)
               else ""))


def _system_render_variant(system_node, user_id, tools=None):
    """The #192 render-cache variant of *system_node* rendered for
    *user_id*. The owner's is _render_variant alone (the key their cached
    renders already use). Someone else's render of it (a reply in a
    public thread) has the personal placeholders blanked and its own
    toggles, so it is keyed by that user: it never reads the owner's
    render, and never overwrites it.

    *tools*: whether the call rendering it has tools (an agentic chain);
    None reads it from the node's own prompt, as render_system_message
    does. A call without tools renders the recent raw window with the
    text of the saved references it quotes, one with tools names them
    (_recent_raw_reference_lines), so the two never share a render: a
    render without tools takes the "t0" suffix, and the agentic renders
    keep the key they had."""
    variant = _render_variant(user_id)
    if not node_is_users(system_node, user_id):
        variant += f"r{user_id}"
    if tools is None:
        tools = chain_has_agentic_prompt([system_node])
    if not tools:
        variant += "t0"
    return variant


def _account_ai_usage(user_id):
    """The account's AI-usage setting. The artifacts index is licensed by
    it (#326), so it is part of the render variant above: a switch takes
    a fresh cache key rather than replaying the old verdict."""
    owner = User.query.get(user_id)
    return (owner.default_ai_usage if owner is not None else None) or "none"


USER_ARTIFACTS_INDEX_PLACEHOLDER = "{user_artifacts_index}"
# The four resolved together by get_user_artifacts_context.
_ARTIFACT_PLACEHOLDERS = (
    USER_MEMORY_PLACEHOLDER, USER_SCRATCHPAD_PLACEHOLDER,
    USER_INTENTIONS_PLACEHOLDER, USER_ARTIFACTS_INDEX_PLACEHOLDER,
)
# Every placeholder that resolves to the user's own data ({user_export}
# too, matched by USER_EXPORT_PATTERN since it takes parameters).
PERSONAL_PLACEHOLDERS = (
    USER_PROFILE_PLACEHOLDER, USER_TODO_PLACEHOLDER,
    USER_RECENT_PLACEHOLDER, USER_RECENT_RAW_PLACEHOLDER,
    USER_AI_PREFERENCES_PLACEHOLDER,
) + _ARTIFACT_PLACEHOLDERS


def node_is_users(node, user_id):
    """True when *node* belongs to *user_id*: they wrote it, or (an AI
    reply) asked for it. Only such a node's personal placeholders resolve
    in that user's reply."""
    return (node.human_owner_id or node.user_id) == user_id


# Matches exactly what the resolvers fill: the plain placeholders above
# (each resolved by exact string) and every {user_export...} form
# (resolved by USER_EXPORT_PATTERN).
PERSONAL_PLACEHOLDER_PATTERN = re.compile(
    "|".join(re.escape(p) for p in PERSONAL_PLACEHOLDERS)
    + "|" + USER_EXPORT_PATTERN.pattern)


def blank_personal_placeholders(text):
    """*text* with every personal placeholder removed. A node of someone
    else's in the reply's chain (their system prompt in a public thread,
    a message of theirs) contributes none of its pinned data, and none of
    the requester's either: the placeholders read as empty. Removal
    repeats until none is left, so a placeholder nested in another
    ("{user_{user_todo}profile}") cannot leave a new one behind. Callers
    also never resolve placeholders in such a node."""
    while True:
        text, removed = PERSONAL_PLACEHOLDER_PATTERN.subn("", text)
        if not removed:
            return text


def _own_pin(row, user_id):
    """*row* (an artifact version pinned on a node) when it is *user_id*'s,
    else None. Callers resolve only nodes of the user's own; this keeps
    any other path from handing a model someone else's version."""
    if row is not None and row.user_id != user_id:
        logger.warning(
            "Pinned %s %s belongs to user %s, not %s; not used",
            type(row).__name__, row.id, row.user_id, user_id)
        return None
    return row


# Within-turn retrieval loop (#158, text mode only). When the model calls one
# of these tools, the retrieved content is injected back into the message
# stream and the model is re-called so it answers WITH the content in the same
# turn — instead of the cross-turn injection done by _scan_proposal_statuses.
# read_artifact pulls a UserArtifact by kind, and the user's todo list (its
# own model, no longer shown inline — #158 Slice 3) as kind 'todo' (#218);
# semantic_search pulls relevant snippets from the user's own archive by
# meaning (#155). read_todo was the todo's own tool before #218: no longer
# offered, but older threads' prompts still name it, so a call to it is
# served as read_artifact on 'todo', and the results it left in
# tool_calls_meta still resolve.
RETRIEVAL_TOOLS = {"read_artifact", "read_todo", "semantic_search",
                   "read_full"}
# The read_artifact kind that reads the UserTodo row instead of a
# UserArtifact (#218).
TODO_KIND = "todo"
# Max number of interim tool round-trips before the model must answer.
# The within-turn loop continues after EVERY tool call (retrieval AND action
# tools like update_artifact) — models follow the standard tool-use contract
# and expect a result round; ending the turn on an action call made them
# leave one-line preambles ("noting this in memory") as the whole answer.
MAX_RETRIEVAL_ROUNDS = 5


class EmptyTruncatedReplyError(RuntimeError):
    """The model hit its output limit before writing any text or tool call
    — typically a model that always thinks, spending the whole budget on
    reasoning over a long input. Saving that as a completed reply showed
    the user a blank node and silently dropped the artifact write they
    asked for. A retry of the same request tends to hit the same limit,
    so the message steers toward a smaller request, not a retry."""

    USER_MESSAGE = (
        "The model used up its whole output limit working through this "
        "request before it could write a reply, so this reply is empty. "
        "Sending the same request again will likely hit the same limit — "
        "try breaking it into smaller steps (e.g. one section or one "
        "question at a time, or the review and the artifact update as "
        "separate messages).")

    def __init__(self):
        super().__init__(self.USER_MESSAGE)

    user_text = USER_MESSAGE


# Retry schedule for the loop's CONTINUATION calls: sleep lengths between
# attempts (len == number of retries). A transient provider error (overload,
# timeout) used to kill the whole turn, stranding the continuation node at
# 'processing' forever. Module-level so tests can zero the delays.
CONTINUATION_RETRY_DELAYS = (5, 15)

# The voice TTS worker runs in its own thread (#367). Tests set False to run
# it in the task's thread at the end of the turn: their in-memory database
# is invisible to a second thread.
TTS_STREAM_THREADED = True
# Node.tts_task_id of a node spoken while it is written (#367). llm-status
# reports it as tts_streaming, the browser's cue to attach its TTS stream
# before the reply is complete. (The server-side voice chain marks every
# voice placeholder's TTS 'pending' up front, so the status alone doesn't
# say it.)
LIVE_TTS_TASK_ID = "voice-stream"


def _provider_failure(exc):
    """Whether *exc* is the model call itself failing — the provider's
    error, a dropped connection, our readable wrapper after retries — as
    opposed to anything else raised during a streamed reply (a bug, the
    task's soft time limit). Only the former leaves a cut-off reply
    (#367); the classes of backend.llm_providers are looked up at call
    time so a stubbed module in tests can't break the check."""
    import anthropic
    import httpx
    import openai
    classes = [anthropic.APIError, openai.APIError, httpx.TransportError]
    providers = sys.modules.get("backend.llm_providers")
    for name in ("ProviderUnavailableError", "ProviderAccountError",
                 "OpenAIStreamError"):
        cls = getattr(providers, name, None)
        if isinstance(cls, type) and issubclass(cls, BaseException):
            classes.append(cls)
    return isinstance(exc, tuple(classes))


def reply_error_text(exc):
    """What the reply's owner reads for a failed reply (llm_task_error):
    the exception's own text only where it is written for the user
    (error_privacy.user_written_text), otherwise a fixed message. The
    exception is logged and sent to Sentry, never stored."""
    from backend.utils.error_privacy import (
        REPLY_FAILED_TEXT, user_written_text,
    )
    return user_written_text(exc) or REPLY_FAILED_TEXT


def _account_failure(exc):
    """Whether *exc* is a call refused for an account reason (#369):
    retrying won't help until someone fixes the account, and the error
    already says so to the user. Looked up at call time, like
    _provider_failure."""
    cls = getattr(sys.modules.get("backend.llm_providers"),
                  "ProviderAccountError", None)
    return (isinstance(cls, type) and issubclass(cls, BaseException)
            and isinstance(exc, cls))


def _policy_block(exc):
    """The provider's code when *exc* is a request its content-policy
    filter blocked (llm_providers.policy_block_code), else None. Such a
    request is never sent again automatically (Peter, 2026-11-04). Looked
    up at call time, like _provider_failure."""
    fn = getattr(sys.modules.get("backend.llm_providers"),
                 "policy_block_code", None)
    code = fn(exc) if callable(fn) else None
    return code if isinstance(code, str) else None


def _raise_for_account_failure(exc, provider, model=None, model_call=True,
                               api_key=None):
    """llm_providers.raise_for_account_failure for a provider key
    ("anthropic" / "openai"); a no-op where the module is stubbed.
    *api_key* is the key the call used; only its role is reported."""
    providers = sys.modules.get("backend.llm_providers")
    raise_for = getattr(providers, "raise_for_account_failure", None)
    names = getattr(providers, "PROVIDER_NAMES", None)
    if callable(raise_for) and isinstance(names, dict):
        raise_for(exc, names.get(provider, provider), model, model_call,
                  api_key=api_key)


def _start_voice_tts_stream(llm_node, user_id, source_mode, call=None,
                            at_once=False):
    """A voice turn's live TTS worker (#367), or None when the reply isn't
    spoken while it is written (not voice, STREAMING_VOICE_TTS off, no TTS
    key). Marks the node's TTS 'processing' first — the SSE the browser
    opens for it refuses otherwise — and the batch path then leaves the
    node alone. *call*: a live call's reply (CallReply), which is always
    spoken while it is written; *at_once*: so is its closing turn."""
    from backend.utils.privacy import speech_allowed
    if (source_mode != "voice"
            or not (call is not None or at_once
                    or flask_app.config.get("STREAMING_VOICE_TTS"))
            or llm_node.audio_tts_url
            or not speech_allowed(llm_node, User.query.get(user_id))):
        return None
    from backend.utils.api_keys import get_speech_key
    api_key = get_speech_key(flask_app.config)
    if not api_key:
        return None
    from backend.utils.tts_stream import (
        OpenAITTSAudio, VoiceTTSStream, audio_root_path)
    turn = VoiceTTSStream(
        flask_app, user_id, audio_root_path(),
        audio=OpenAITTSAudio(api_key, user_id), threaded=TTS_STREAM_THREADED,
        **({"call": call} if call is not None else {}))
    llm_node.tts_task_status = 'processing'
    llm_node.tts_task_id = LIVE_TTS_TASK_ID
    db.session.commit()
    turn.open_node(llm_node)
    return turn


def _dispatch_voice_tts(node_id, user_id):
    """Enqueue TTS generation for a finalized voice-turn node.

    Voice turns dispatch TTS per node at that node's OWN finalization —
    the interim step's audio must be playable while the continuation call
    is still generating (it can run for minutes after a long sharing).
    A chained-after-the-task dispatch (the old design) blocked the interim
    audio behind the whole turn.

    Dispatch failures are logged, never raised: a missing TTS is
    recoverable (the SSE stream reports no chunks and the frontend's 60s
    safety net kicks in), a failed LLM turn is not.
    """
    try:
        import os
        import pathlib
        from backend.tasks.tts import generate_tts_audio
        audio_root = str(pathlib.Path(
            os.environ.get("AUDIO_STORAGE_PATH", "data/audio")).resolve())
        generate_tts_audio.delay(
            node_id, audio_root, requesting_user_id=user_id)
    except Exception:
        logger.exception(
            "Failed to dispatch voice TTS for node %s", node_id)


# ── Relative quote labels ────────────────────────────────────────────────
# semantic_search previews tag each match with a short label ([A], [B], …)
# and the model quotes by label ({quote:A}). The server canonicalizes
# labels to absolute {quote:<node_id>} / {quote_ext:<item_id>} markers
# BEFORE the text is stored or scanned for pulls — the stored lore is
# self-contained, and the model never copies a multi-digit id (which it
# reliably typos; labels it doesn't).
# A saved reference read or named this turn is quoted by its name too,
# {quote:reference N} (quotes.reference_name).
_LABEL_QUOTE_RE = re.compile(
    r'\{quote:([A-Za-z]{1,2}|reference\s*#?\s*\d+)\}', re.IGNORECASE)


def _quote_label(n):
    """0 → A, 1 → B, … 25 → Z, 26 → AA, 27 → AB, …"""
    label = ""
    n += 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        label = chr(ord("A") + rem) + label
    return label


def _next_quote_label(quote_labels):
    """The next search-result label of the turn: the letter labels
    count, the saved references' names ("REFERENCE 12") do not."""
    return _quote_label(sum(1 for k in quote_labels if k.isalpha()))


def _label_key(label):
    """The quote_labels key of *label*: a letter label upper-cased, a
    saved reference's name in its one written form ("REFERENCE 12")."""
    ref_id = reference_id_from_name(label)
    if ref_id is not None:
        return reference_name(ref_id).upper()
    return label.upper()


def _canonicalize_quote_labels(text, quote_labels):
    """Rewrite {quote:<label>} markers to absolute references using this
    turn's label map ({label: ("node"|"external", id)}). Unknown labels are
    left as-is (they render as literal text — visible, not wrong).

    A saved reference's name is a label too, {quote:reference N}, for a
    reference of the user's this turn read by name or its recent raw
    window names (both put it in the map); any other N stays as written.
    A bare {quote:N} is an entry's id and is never rewritten: nothing in
    it says whether the model meant reference N."""
    if not text or not quote_labels:
        return text

    def repl(match):
        target = quote_labels.get(_label_key(match.group(1)))
        if target is None:
            return match.group(0)
        kind, ref_id = target
        if kind == "external":
            return "{quote_ext:%d}" % ref_id
        return "{quote:%d}" % ref_id

    return _LABEL_QUOTE_RE.sub(repl, text)


def _bump_surfaced_references(text, user_id, already_bumped, node=None,
                              decided_at=None, picked_by=None,
                              already_logged=None):
    """Eagerly record surfacing history for every {quote_ext:ID} in *text*
    (content is encrypted at rest, so this can't be derived later). Bumps
    each item at most once per turn via *already_bumped*. Committed by the
    caller's surrounding commit.

    With *node* (the node *text* is stored on), each quoted reference is
    also logged as a recommendation of this reply (FeedPick kind 'quote',
    #352) — the model that chose it, when the turn started, what it could
    know of the user's marks — once per reference per turn
    (*already_logged*). A Read reply's picks already have their rows."""
    if node is not None and already_logged is not None:
        from backend.utils.reference_log import log_quotes
        log_quotes(node, text, user_id, decided_at, picked_by,
                   already_logged)
    ids = [i for i in find_ext_quote_ids(text) if i not in already_bumped]
    if not ids:
        return
    items = ExternalItem.query.filter(
        ExternalItem.id.in_(ids),
        ExternalItem.user_id == user_id,
    ).all()
    now = datetime.utcnow()
    for item in items:
        item.surfaced_count = (item.surfaced_count or 0) + 1
        item.last_surfaced_at = now
        already_bumped.add(item.id)
# Depth for resolving read_full content. 1 = the read item's OWN content
# only; any {quote:ID} nested inside it stays as a placeholder the model can
# read explicitly next round. Recursive resolution (the default depth 3)
# inlines cross-quoted nodes once PER PATH, which for a densely
# cross-referenced archive blows the context up combinatorially (saw a
# 2.77M-token prompt). The model saw previews and chose ONE item; give it
# exactly that.
QUOTE_PULL_DEPTH = 1
# Hard char caps so a single huge node or a pathological read can never
# overflow the window on the (otherwise unguarded) continuation call. Tied
# to the per-node content cap the app already enforces on writes
# (NODE_CHAR_CAP = 100k): a read_full result is bounded to one node's worth
# (legacy/imported nodes can exceed the write cap, so this still bites),
# and the whole per-round injection — reads + search previews + an
# artifact/todo read — to twice that. ~4 chars/token → ~25k / ~50k tokens.
MAX_QUOTE_PULL_CHARS = NODE_CHAR_CAP
MAX_RETRIEVAL_INJECTION_CHARS = NODE_CHAR_CAP * 2
# Threshold for the within-turn echo of an update_artifact write: changes
# come back as a unified diff, but past this size the rewrite was
# substantial and the full new text is clearer (and usually shorter than
# its diff), so the echo switches to the full content. Creations always
# echo in full. The echo itself is uncapped — the round-level
# MAX_RETRIEVAL_INJECTION_CHARS above is the final defense.
ARTIFACT_ECHO_DIFF_THRESHOLD_CHARS = 4000

# ── Voice tool definitions ──────────────────────────────────────────────

VOICE_TOOLS = [
    {
        "name": "apply_todo_changes",
        "description": (
            "Apply previously proposed todo changes to the user's actual "
            "todo list. Call this ONLY when the user explicitly confirms "
            "they want to apply the changes (e.g. 'ok apply those "
            "changes', 'yes update my todo', 'go ahead'). Do not call "
            "proactively. Do not call if changes were already applied "
            "(check the context notes for apply status). "
            "Always produce a text response — the user needs to hear "
            "what happened as they are interacting via voice."
        ),
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "name": "apply_github_issue",
        "description": (
            "Create the previously proposed GitHub issue(s). Call this "
            "ONLY when the user explicitly confirms they want to create "
            "the issue (e.g. 'yes create it', 'go ahead', 'file that'), "
            "after you have told them that the issue will be public on "
            "GitHub and will show their Loore username; if you have not "
            "told them yet, tell them and ask first, and do not call. "
            "When the reply proposed several issues, this creates only "
            "the last one unless you say which: pass issue_numbers for "
            "some (e.g. 'all except the marketing one': list the "
            "others), or all=true for every one not created yet. "
            "Do not call proactively. Do not call if the issue was "
            "already created (check the context notes for apply status). "
            "Always produce a text response — the user needs to hear "
            "what happened as they are interacting via voice."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "all": {
                    "type": "boolean",
                    "description": (
                        "Optional. true creates every proposed issue "
                        "that is not created yet."
                    ),
                },
                "issue_numbers": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": (
                        "Optional. The 1-based positions of the proposed "
                        "issues to create, in the order the reply lists "
                        "them."
                    ),
                },
            },
            "required": [],
        },
    },
    {
        "name": "update_artifact",
        "description": (
            "Create or update one of the user's artifacts — persistent "
            "documents that survive across sessions. Built-in kinds: "
            "'memory' (durable facts and observations about the user "
            "worth remembering long-term — write here whenever you learn "
            "something that future sessions should know), 'scratchpad' "
            "(your working notes for ongoing threads of work), and "
            "'intentions' (the user's long-running aspirations you help "
            "them clarify and track — see the Intentions section of your "
            "instructions). You can "
            "also create new kinds for the user on request (e.g. "
            "'reading-list'). Write with `edits` (targeted exact-match "
            "replacements against the current version — cheaper and "
            "faster) for small changes, or `updated_content` (the FULL "
            "new text) when creating or rewriting heavily. Either way a "
            "new version is stored and old versions stay in history. "
            "Every change to an existing artifact names the version it "
            "is based on (`base_version`); if the artifact has changed "
            "since, nothing is saved and the result gives you its "
            "current text and version to retry against. "
            "Call proactively for memory-worthy facts; no confirmation "
            "is needed. Always produce a text response alongside the "
            "call."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "description": (
                        "Artifact slug: 'memory', 'scratchpad', or a "
                        "short lowercase dash-separated name for a "
                        "custom artifact."
                    ),
                },
                "base_version": {
                    "type": "integer",
                    "description": (
                        "The version your change is based on: the vN "
                        "shown on the inline copy, in a read_artifact "
                        "result, or in the result of your last write to "
                        "it. Required when the artifact exists; leave it "
                        "out when creating a new one."
                    ),
                },
                "updated_content": {
                    "type": "string",
                    "description": (
                        "The complete new artifact text as markdown. "
                        "Required when creating; for updates prefer "
                        "`edits` unless most of the text changes. Carry "
                        "forward everything still relevant from the "
                        "current version."
                    ),
                },
                "edits": {
                    "type": "array",
                    "description": (
                        "Targeted replacements applied in order to the "
                        "current version — use for small changes instead "
                        "of resending the full text. Each old_text must "
                        "match the current content exactly (whitespace "
                        "included) and occur exactly once; the whole call "
                        "fails cleanly if any edit doesn't apply."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "old_text": {
                                "type": "string",
                                "description": (
                                    "Exact text to replace (must occur "
                                    "exactly once in the current version)."
                                ),
                            },
                            "new_text": {
                                "type": "string",
                                "description": "The replacement text.",
                            },
                        },
                        "required": ["old_text", "new_text"],
                    },
                },
                "title": {
                    "type": "string",
                    "description": (
                        "Display title. Only needed when creating a new "
                        "custom artifact."
                    ),
                },
                "description": {
                    "type": "string",
                    "description": (
                        "One-line summary of what this artifact is for, "
                        "shown in the index/nav. Set it when creating a new "
                        "kind; for built-in kinds and updates you can omit "
                        "it (the existing/default description is kept)."
                    ),
                },
            },
            "required": ["kind"],
        },
    },
    {
        "name": "read_artifact",
        "description": (
            "Request the full content of one of the user's artifacts "
            "listed in the artifacts index, the todo list (as 'todo') "
            "included. The content, with an artifact's version, is "
            "injected back into your context within the same turn and you "
            "answer with it. Use this for artifacts in the index: the "
            "inline ones are in your context already, as they were at the "
            "start of the conversation, and your own writes since appear "
            "with their changes. Tell the user you're pulling it up. "
            "Always produce a text response alongside the call."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "description": "Slug of the artifact to read.",
                },
            },
            "required": ["kind"],
        },
    },
    {
        "name": "semantic_search",
        "description": (
            "Search the user's own archive — all their past entries plus "
            "your past replies — by meaning, not keywords; when they have "
            "saved external references (imported tweets, bookmarks, "
            "clipped pages), the same search covers those too. Use it "
            "when the conversation touches something they've likely "
            "written about before, or when they ask about something they "
            "saved ('I bookmarked something about this'), or when a saved "
            "reference would genuinely serve the current thread. Pass a "
            "focused natural-language query describing what to look for. "
            "You get back short PREVIEWS of the top matches, each tagged "
            "with a label like [A], same turn — previews are for TRIAGE. "
            "Before quoting or building your answer on a match whose "
            "preview is marked truncated, read it first with the read_full "
            "tool; then give your final reply. To QUOTE a match in that "
            "reply, reference it by its label, e.g. {quote:A} — the user "
            "sees the full quoted entry or reference card (verbatim, with "
            "attribution); the marker is presentation only and ends your "
            "lookup. When you quote, say "
            "in your own words why it's relevant to what the user is "
            "saying right now — the quote plus your reasoning is the "
            "response, not a link dump. When a preview carries surfacing "
            "history (how often it was already shown), weigh it yourself — "
            "re-quoting something recently shown needs a good reason. When "
            "a preview carries 'marked read by the user': only the user "
            "can set that mark, by hand, so it means they have actually "
            "read it — build on it as shared ground rather than "
            "introducing it as new. You can refine "
            "and search again if the previews miss, and quoting nothing is "
            "always fine. Labels are your private triage handles: use them "
            "only inside {quote:...} markers — in prose, refer to matches "
            "by content or author ('that entry about the garden', 'the "
            "@visa thread'), never by label. "
            "Tell the user you're checking their archive; "
            "don't search for things already in your context. Always "
            "produce a text response alongside the call."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "What to look for — the meaning you're after, "
                        "phrased like a sentence the user might have written "
                        "about it (this is semantic similarity, not keyword "
                        "match, so describe the idea, not search terms). "
                        "Search one topic at a time."
                    ),
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "read_full",
        "description": (
            "Read one semantic_search match in full — pass its label from "
            "this turn's search results (e.g. 'B'), or a numeric archive "
            "entry id from your context, or 'reference N' for a saved "
            "reference your context names that way. Use it BEFORE quoting "
            "or building your answer on anything longer than its preview "
            "(previews mark themselves truncated). The full text comes "
            "back the next step; then write your final reply — with "
            "{quote:<label>}, or {quote:reference N} for a saved reference "
            "read by name, if you want the user to see it quoted. Always "
            "produce a text response alongside the call."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "ref": {
                    "type": "string",
                    "description": (
                        "A label from this turn's search results ('A', "
                        "'B', …), a numeric archive entry id, or "
                        "'reference N' for a saved reference."
                    ),
                },
            },
            "required": ["ref"],
        },
    },
    {
        "name": "apply_feedback",
        "description": (
            "Send the previously proposed feedback to the Loore team. Call "
            "this ONLY when the user explicitly confirms they want it sent "
            "(e.g. 'yes send it', 'go ahead', 'pass that on'). Do not call "
            "proactively. Do not call if the feedback was already sent "
            "(check the context notes for apply status). To PROPOSE feedback "
            "in the first place, write it under a `### Feedback` heading "
            "instead (see the submit-feedback guidance) — that shows the user "
            "what you'd send and gives them a Send button. "
            "Always produce a text response — the user needs to hear what "
            "happened as they are interacting via voice."
        ),
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "name": "apply_share",
        "description": (
            "Save the previously proposed share as a PRIVATE draft on the "
            "user's Share page. Call this ONLY when the user explicitly "
            "confirms they want it saved (e.g. 'yes save that', 'add it to "
            "my shares'). Do not call proactively. Do not call if the share "
            "was already saved (check the context notes for apply status). "
            "Saving does NOT publish — the user publishes from their Share "
            "page as a separate action. To PROPOSE a share in the first "
            "place, write it in a fenced `:::share` block instead (see the "
            "share guidance) — that shows the user exactly what would be "
            "saved and gives them a Save button. Always produce a text "
            "response — the user needs to hear what happened as they are "
            "interacting via voice."
        ),
        "input_schema": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
]


# In the list only while ERRANDS_V1 is on (gated_voice_tools).
ERRAND_TOOL = {
    "name": "apply_errand",
    "description": (
        "Have the note written for the errand you offered earlier (the "
        "### Errand heading at the end of your reply). Call this ONLY when "
        "the user says yes to that offer (e.g. 'yes, write the note', 'do "
        "that'), never in the turn in which you offer it. It only has the "
        "note written: nothing goes out before the user has read it and "
        "pressed \"Send it\" themselves, so say that the note is waiting "
        "for them on the screen, and never that you are looking or have "
        "looked anything up. Always produce a text response."
    ),
    "input_schema": {
        "type": "object",
        "properties": {},
        "required": [],
    },
}


def gated_voice_tools(config):
    """The agentic voice tool list, with gated tools filtered out:
    ``semantic_search`` + ``read_full`` behind the ``SEMANTIC_SEARCH_AGENTIC``
    env killswitch (on for every user otherwise — own-archive search is
    not a per-user opt-in, #329; the "External references" toggle only
    decides whether the search ALSO returns saved references, inside the
    handler) and ``apply_share`` behind ``SHARE_V1`` (Upload v1); and
    ``apply_errand`` added behind ``ERRANDS_V1`` (A.240).

    Shared by BOTH generation and the #187 pre-warm so their tool prefix is
    byte-identical: tools sit at the front of the Anthropic cache prefix, so
    any divergence here silently busts the whole cache — the warm writes a
    tool set generation never reads (observed as read=0 with the warm
    keeping semantic_search while generation dropped it). The list depends
    on config only, so the two callers cannot diverge."""
    dropped = set()
    if not config.get("SEMANTIC_SEARCH_AGENTIC", True):
        dropped.add("semantic_search")
        dropped.add("read_full")
    if not config.get("SHARE_V1", False):
        dropped.add("apply_share")
    tools = VOICE_TOOLS
    if config.get("FIX_REQUESTS_V1"):
        # An issue is then filed without the person's username: the tool
        # says so, as the prompts do.
        from backend.utils.prompts import issue_notice_as_filed
        tools = [{**t, "description": issue_notice_as_filed(
                     t["description"], on=True)}
                 if t.get("name") == "apply_github_issue" else t
                 for t in tools]
    added = [ERRAND_TOOL] if config.get("ERRANDS_V1", False) else []
    if not dropped and not added:
        return tools
    return [t for t in tools if t.get("name") not in dropped] + added


_ARTIFACT_KIND_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,47}$')

# UserArtifact kinds that are injected INLINE in the agentic prompt (each has
# its own placeholder/tag) and therefore must be EXCLUDED from the artifacts
# index — otherwise they'd appear both inline and in the index. Single source
# of truth for both index-exclusion spots in get_user_artifacts_context.
# intentions (#150/#202) has an ambient {user_intentions} placeholder, so it
# belongs here too.
ALWAYS_INLINE_KINDS = UserArtifact.INLINE_KINDS

# Kinds that are NOT UserArtifacts — they're separate single-row models or
# system-managed, so update_artifact must refuse them. Without this guard the
# model could create a UserArtifact named e.g. "todo" that shadows and
# silently diverges from the real UserTodo. Each value is a message pointing
# the model at the correct path. (ai_preferences is NOT here — Slice 5 folded
# it into the UserArtifact model, so it's a normal writable artifact now.)
# The keys are UserArtifact.RESERVED_KINDS, which the artifact routes refuse
# too (#218).
RESERVED_ARTIFACT_KINDS = {
    "todo": ("Todo changes go through proposals — put them under the "
             "### Completed / ### New Tasks / ### Priority Order headings in "
             "your reply; don't write the todo with update_artifact."),
    "profile": ("The profile is system-generated and read-only — there is no "
                "tool to edit it."),
    "recent_context": "Recent context is system-generated and can't be edited.",
    # The person's own Home page (utils/own_home.py): a program, written in
    # a request of its own that carries none of their writing.
    "own_home": ("Their own Home page isn't an artifact and can't be read or "
                 "changed in a conversation. They change it themselves on "
                 "Home, under \"Change this page\"."),
}

# update_artifact on a kind whose latest version AI may not read (ai_usage
# 'none'). Refused whole: edits would read that version, a diff echo would
# send it to the next call, and a full replacement would put a model's
# version over the user's newer one (Peter, 2026-10-01: content marked
# 'none' is never sent to a model). The user's version stays the latest.
ARTIFACT_KEPT_FROM_AI_ERROR = (
    "The user's latest version of '{kind}' is kept away from AI (AI usage "
    "None), so it can't be read or changed here. Nothing was saved.")

# semantic_search for a user whose account's Default AI usage is None:
# the search words would go to an embedding model, so nothing is searched
# (Peter, 2026-11-13: no search for accounts set to None).
SEARCH_TOOL_ACCOUNT_NONE_ERROR = (
    "Search is off for this user: their Default AI usage is set to None, "
    "so nothing is sent to the search model. Nothing was searched.")

# read_full on a saved reference for a user whose account's Default AI
# usage is None. A saved reference has no AI usage of its own, so the
# account's setting decides for it (privacy.account_allows_ai), as for
# search and for reading it aloud. A reference the window names, because
# one of the user's entries open to AI quotes it, opens as before.
READ_REFERENCE_ACCOUNT_NONE_ERROR = (
    "Saved references are off for this user: their Default AI usage is "
    "set to None, so no saved reference is opened. Nothing was read.")

# semantic_search for a user who keeps their writing with a provider
# other than the embedding model's (profile_providers.kept_from_embeddings):
# the search words would go to that model, so nothing is searched.
SEARCH_TOOL_ONE_PROVIDER_ERROR = (
    "Search of the archive is off for this user: search data would be "
    "computed by another provider than the one they chose to keep their "
    "background work with. Nothing was searched.")


def _todo_index_line(user_id, pinned_node=None):
    """Index line for the user's todo list, or None if it's AI-blocked.

    Todo is its own model (not a UserArtifact) and since #158 Slice 3 is no
    longer shown inline — it appears in the index and is pulled on demand via
    read_artifact on kind 'todo' (#218), which pins the version it read to
    the fetching node. System nodes therefore no longer pin a todo at
    session start; only legacy nodes (or custom prompts embedding
    {user_todo}) carry one, and it's honored when present, falling back to
    latest otherwise.
    A todo the user opted out of AI access is omitted entirely; an
    absent or empty todo is still listed (as ``(empty)``) so the model knows
    the surface exists. No open/priority counts (noise).
    """
    todo = _own_pin(
        pinned_node.get_artifact("todo") if pinned_node else None, user_id)
    if todo is None:
        todo = UserTodo.query.filter_by(user_id=user_id).order_by(
            UserTodo.created_at.desc()
        ).first()
    if todo is not None and todo.ai_usage not in AI_ALLOWED:
        return None  # privacy: user opted this todo out of AI access
    content = (todo.get_content() if todo else "") or ""
    if content.strip():
        suffix = f"(~{approximate_token_count(content)} tokens)"
    else:
        suffix = "(empty)"
    return f"- {TODO_KIND} — the user's running task list {suffix}"


def inline_artifact_text(row):
    """An inline artifact's text in the prompt (memory, scratchpad,
    intentions, AI preferences): a header naming its version, numbered as
    the artifacts page numbers it, then the text (#604). The copy is the
    version pinned when the conversation started, so a write to it names
    that version as its base_version. Both render paths
    (render_system_message and the generation loop) take it from the
    resolvers below, so the cached prefix stays byte-identical."""
    return (f"[{row.kind} · v{version_number(row)}, as of the start of "
            f"this conversation]\n{row.get_content() or ''}")


def get_user_artifacts_context(user_id, pinned_node=None, usage=None,
                               rendered=None, tools=False):
    """Resolve user artifacts for the agentic prompt (#158).

    Returns (memory_content, scratchpad_content, intentions_content,
    index_text). Pinned to the per-session snapshot recorded on
    *pinned_node* (#191 semantics), falling back to latest for legacy
    nodes. ai_usage is re-checked on resolved rows. Each inline text
    starts with its version header (inline_artifact_text, #604).
    The todo list (its own model) is listed in the index too, pulled via
    read_artifact like the rest (#158 Slice 3, #218).

    Each row that reaches the text reports to *usage* (a ContextUsage,
    #326) under its placeholder: memory, scratchpad and intentions by
    their own ai_usage. The index reports the account's AI-usage setting
    instead of its rows' (Peter, 2026-10-01).
    *rendered* is the set of the four placeholders the text being
    rendered actually carries (None = all of them): a row whose
    placeholder is absent never reaches the payload, so it does not
    report.
    *tools*: whether the call can write the intentions. Then the inferred
    ones the person deleted before the conversation started stand under
    the list, so that they are not inferred again
    (utils/deleted_intentions; nothing without Introductions).
    """
    artifacts = {
        kind: a for kind, a in (
            pinned_node.get_user_artifacts() if pinned_node else {}).items()
        if _own_pin(a, user_id) is not None
    }
    if not artifacts:
        artifacts = UserArtifact.latest_per_kind(user_id)
    artifacts = {
        kind: a for kind, a in artifacts.items()
        if a.ai_usage in AI_ALLOWED
    }
    # The Saved References Digest is listed only while "External
    # references" is on (_digest_open_to_ai). The render variant carries
    # the switch (`e`, and `k` under the killswitch), so a switch takes a
    # fresh render-cache key and no cached index outlives it. The digest
    # itself is kept.
    if not _digest_open_to_ai(user_id):
        artifacts.pop(REFERENCES_DIGEST_KIND, None)

    memory = artifacts.get("memory")
    scratchpad = artifacts.get("scratchpad")
    intentions = artifacts.get("intentions")
    memory_content = inline_artifact_text(memory) if memory else ""
    scratchpad_content = (
        inline_artifact_text(scratchpad) if scratchpad else "")
    intentions_content = (
        inline_artifact_text(intentions) if intentions else "")

    def _reports(placeholder):
        return usage is not None and (rendered is None
                                      or placeholder in rendered)

    for placeholder, row in ((USER_MEMORY_PLACEHOLDER, memory),
                             (USER_SCRATCHPAD_PLACEHOLDER, scratchpad),
                             (USER_INTENTIONS_PLACEHOLDER, intentions)):
        if row is not None and _reports(placeholder):
            usage.note_row(placeholder, row, f"the {row.kind} artifact")

    if tools:
        from backend.utils.deleted_intentions import conversation_note
        note, noted = conversation_note(
            user_id, (intentions.get_content() or "") if intentions else "",
            before=pinned_node.created_at if pinned_node else None)
        if note:
            intentions_content = "\n\n".join(
                t for t in (intentions_content, note) if t)
            if _reports(USER_INTENTIONS_PLACEHOLDER):
                for row in noted:
                    usage.note_row(USER_INTENTIONS_PLACEHOLDER, row,
                                   "a deleted intention")

    index_lines = []
    # Todo first — it's a curated logistics surface, not a freeform artifact.
    todo_line = _todo_index_line(user_id, pinned_node=pinned_node)
    if todo_line is not None:
        index_lines.append(todo_line)
    present = set()
    for kind, artifact in sorted(artifacts.items()):
        if kind in ALWAYS_INLINE_KINDS:
            continue
        present.add(kind)
        tokens = approximate_token_count(artifact.get_content() or "")
        desc = (artifact.description or "").strip()
        desc_part = f": {desc}" if desc else ""
        index_lines.append(
            f"- {kind} — \"{artifact.title}\"{desc_part} (~{tokens} tokens)")
    # Built-in default kinds with no content yet still belong in the index so
    # the model knows they exist and writes to them (e.g. predictions)
    # rather than creating a duplicate custom artifact.
    for kind, title in UserArtifact.DEFAULT_KINDS.items():
        if kind in ALWAYS_INLINE_KINDS or kind in present:
            continue
        desc = (UserArtifact.DEFAULT_DESCRIPTIONS.get(kind) or "").strip()
        desc_part = f": {desc}" if desc else ""
        index_lines.append(f"- {kind} — \"{title}\"{desc_part} (empty)")
    index_text = "\n".join(index_lines) if index_lines else "(none)"
    if _reports(USER_ARTIFACTS_INDEX_PLACEHOLDER):
        # The index (titles and descriptions) follows the account's
        # AI-usage setting, not each listed row's (Peter, 2026-10-01): an
        # old 'chat' artifact the model never opens does not keep a Train
        # account's threads off the training key. Opening one
        # (read_artifact) still counts by that row. The setting is in the
        # render variant, so a cached verdict cannot outlive a switch.
        # Of an account that has had an X API pre-fill, the index's model-
        # written titles and descriptions read as Chat (#689).
        from backend.utils.privacy import X_API_INPUT, x_api_account
        index_licence = usage.licence(USER_ARTIFACTS_INDEX_PLACEHOLDER)
        if x_api_account(user_id):
            index_licence.to_chat(
                "the artifacts index of an account with X API posts",
                X_API_INPUT)
        else:
            index_licence.note_usage(
                _account_ai_usage(user_id), "the account's AI-usage "
                "setting (artifacts index)")
    return memory_content, scratchpad_content, intentions_content, index_text


def get_user_ai_preferences_content(user_id, pinned_node=None, usage=None):
    """Resolve the AI preferences for an LLM prompt.

    Since #158 Slice 5, AI preferences are a ``UserArtifact`` kind
    ('ai_preferences'): the node's pinned snapshot (#191) if present, else the
    latest. ai_usage is re-checked on the resolved row so a mid-session
    opt-out is honored. (The pre-fold UserAIPreferences fallback was removed
    once the backfill migrates rows + node pins; the table is dropped in
    #219.) The row reports to *usage* (#326). The text starts with its
    version header (inline_artifact_text, #604).
    """
    art = None
    if pinned_node is not None:
        art = _own_pin(
            pinned_node.get_user_artifacts().get("ai_preferences"), user_id)
        if art is not None and art.ai_usage not in AI_ALLOWED:
            art = None
    if art is None:
        art = UserArtifact.latest_for(user_id, "ai_preferences")
    if art is not None and art.ai_usage in AI_ALLOWED:
        if usage is not None:
            usage.note_row(USER_AI_PREFERENCES_PLACEHOLDER, art,
                           "the ai_preferences artifact")
        return inline_artifact_text(art)
    return None


def _carries_circle_text(node_chain, llm_node=None):
    """The prompt is written in, or carries a node of, a circle-shared
    thread (Circles): it stays off the training key, whatever the nodes'
    ai_usage and whoever wrote them. People shared that text with
    people, not with training."""
    if llm_node is not None and llm_node.audience_root_id is not None:
        return True
    return any(n.privacy_level == "circles"
               and n.audience_root_id is not None for n in node_chain)


def _load_node_chain(parent_node, user_id, in_shared_thread=False,
                     go_past=frozenset()):
    """Root-first ancestor chain ending at *parent_node*, with every
    node's DEK unwrapped in one concurrent batch. The message builder
    decrypts each node of the chain; on a cold Celery worker a 120-deep
    thread paid ~80 ms of KMS latency per node, in sequence, before the
    model was even called.

    The chain holds only what *user_id* (the user the reply is for) can
    see: the walk stops below the first ancestor they cannot see (or
    could not see before it was deleted), so nothing above it reaches
    the model. One kind of node is passed through instead: a prompt
    entry the user may not read whose owner also wrote the node under it
    (Text mode continued inside a public thread). It is left out, never
    read, and the walk goes on above it. An ancestor hidden with its owner's deleted account
    (#269) is passed through like a deleted one: the message builder
    sends a notice in its place, as it does after the purge. The node
    the reply is built on must itself be visible.

    Nor does it hold a node whose ai_usage keeps AI out (not chat /
    train): such a node is left out entirely. The reply routes and the
    task refuse a reply under one before this runs (llm_nodes
    .reply_refusal); this is the last line, so a path that misses the
    rule still sends nothing marked 'none'. With nothing left the reply
    is refused (AIUsageRefused).

    Circles: the walk reads as a model acting for the user, so it stops
    below another person's circle-shared node. A reply written in a
    shared thread (*in_shared_thread*: the reply points at the thread's
    entry) reads what its requester reads there, as a reply in a private
    thread reads the thread (still without the nodes marked 'none').
    *go_past*: entries that don't end the walk when the requester may not
    read them (privacy.reply_context_nodes)."""
    from backend.utils.encryption import prefetch_deks
    from backend.utils.privacy import reply_context_nodes, shown_as_deleted
    if user_id is None:
        raise ValueError("_load_node_chain needs the requesting user's id")
    # The same walk the agreement before a reply in a shared thread is
    # worked out from (circles.ai_reply_reads). A prompt entry the user
    # may not read, with a node of its owner's under it in the chain, is
    # left out there, and the walk goes on above it
    # (utils/public_threads.passes_through).
    visible = reply_context_nodes(
        parent_node, user_id, in_shared_thread=in_shared_thread,
        go_past=go_past)
    if not visible:
        raise ValueError(
            f"Node {getattr(parent_node, 'id', None)} is not visible to "
            f"user {user_id}")
    # The account's None also holds for its entries when someone else asks
    # in the same thread: such an entry is left out like one marked 'none'.
    from backend.utils.privacy import node_owner_id, owners_without_ai
    owners_off = owners_without_ai({node_owner_id(n) for n in visible})
    node_chain = [n for n in visible if n.ai_usage in AI_ALLOWED
                  and node_owner_id(n) not in owners_off]
    if len(node_chain) < len(visible):
        logger.warning(
            "Context for node %s: left out %s node(s) whose ai_usage or "
            "owner's account keeps AI out: %s", getattr(parent_node, 'id', None),
            len(visible) - len(node_chain),
            [n.id for n in visible if n not in node_chain])
    if not node_chain:
        from backend.utils.llm_nodes import AIUsageRefused
        raise AIUsageRefused()
    # Not the deleted nodes: their text is never read. The replies' tool
    # records are read with the texts (the history's replays and notes).
    from backend.utils.tool_record import sealed_parts
    live = [n for n in node_chain if not shown_as_deleted(n, user_id)]
    prefetch_deks([n.content for n in live] + sealed_parts(live))
    return node_chain


def shared_prompt_ids(llm_node, node_chain, user_id):
    """Ids of the prompt nodes in *node_chain* whose personal
    placeholders ({user_profile}, {user_memory}, ...) are filled with
    *user_id*'s own latest artifacts although the node is someone
    else's (Circles; Peter, 2026-11-11).

    A prompt node follows its own sharing, like any node: when its
    author shared it with an audience the requester is in, the requester
    reads it, so it is in their chain, and a reply they ask for in a
    shared thread runs under it with THEIR artifacts. The versions
    pinned on the node are its author's and are never read for anyone
    else. A prompt that is not shared with the requester is not in
    their chain at all (_load_node_chain stops below it), and no
    artifact is added to their reply.

    Only for a reply written in a shared thread, and only for prompt
    nodes that are circle-shared: in a public thread someone else's
    prompt keeps its placeholders empty (#483)."""
    if llm_node.audience_root_id is None:
        return frozenset()
    from backend.utils.circles import is_shared_prompt_for
    return frozenset(
        n.id for n in node_chain if is_shared_prompt_for(n, user_id))


def _acknowledged_reads_key(llm_node):
    """The key of the shared prompts the requester agreed to when asking
    for *llm_node* (circles.ai_reply_reads), "" when none was recorded."""
    from backend.utils.circles import AI_READS_MARKER
    try:
        meta = json.loads(llm_node.tool_calls_meta or "[]") or []
    except (json.JSONDecodeError, TypeError):
        return ""
    for entry in meta:
        if isinstance(entry, dict) and entry.get("name") == AI_READS_MARKER:
            return entry.get("key") or ""
    return ""


def _quotable_here(entry_id):
    """The test of _quotable_for_thread for a reply that reads only the
    thread of the shared entry *entry_id*: whoever wrote the text a
    {quote:ID} stands in, the asker too, it resolves only when everybody
    in the thread can read the quoted node."""
    from types import SimpleNamespace
    return _quotable_for_thread(SimpleNamespace(audience_root_id=entry_id))


def _quotable_for_thread(node):
    """For the text of *node*, which someone other than the requester
    wrote (into the thread, or in an entry the requester quotes): the
    test a {quote:ID} in it must pass to be resolved. The quoted node
    must be readable by every reader of *node*: public, or, for a node
    of a circle-shared thread, shared with the same audience. Another
    person's node that the requester reads outside such a thread is
    public, so the quoted node must be public too. Any other quote stays
    as written, as the thread page shows it to a reader who cannot open
    the quoted node; the requester's own access to it does not count."""
    thread = node.audience_root_id

    def ok(node_id):
        quoted = db.session.get(Node, node_id)
        if quoted is None or quoted.deleted_at is not None:
            return False
        if quoted.privacy_level == "public":
            return True
        return (quoted.privacy_level == "circles"
                and quoted.audience_root_id is not None
                and quoted.audience_root_id == thread)
    return ok


def _others_circle_reply_label(node, user_id):
    """For an AI reply in a circle-shared thread that someone other than
    *user_id* asked for: its name in the prompt, "<model> via
    @<requester>" (llm_nodes.circle_reply_label). None for every other
    node, so prompts outside shared threads are unchanged."""
    if node.audience_root_id is None:
        return None
    requester_id = node.human_owner_id
    if requester_id is None or requester_id == user_id:
        return None
    from backend.utils.llm_nodes import circle_reply_label
    requester = User.query.get(requester_id)
    return circle_reply_label(
        node.llm_model, requester.username if requester else None)


def _circle_thread_note(llm_node, node_chain, user_id, model_id,
                        with_profile=False):
    """The closing note of a reply written in a circle-shared thread: how
    the entries are named, so the model can follow the discussion; who
    asked, that only they read the reply until they share it (every new
    reply is Only me), and that it is written to them. The question may be
    one they put to another person of the thread, so without this a reply
    can turn to somebody who will not see it. Also in the author's private
    branch below a reader's reply (the reply points at no entry, and the
    reader's text is in the prompt). None everywhere else."""
    from backend.utils.circles import others_in
    in_thread = llm_node.audience_root_id is not None
    if not in_thread and not others_in(node_chain, user_id):
        return None
    from backend.utils.llm_nodes import circle_reply_label
    requester = User.query.get(user_id)
    name = requester.username if requester else None
    note = (
        "[This is a thread shared between several people. Each entry "
        "names its author. A reply marked \"<model> via @<name>\" was "
        "written by that person's AI; your own earlier replies are the "
        f"unmarked assistant turns. This reply is asked for by @{name}")
    if in_thread:
        note += (f" and will be shown as "
                 f"\"{circle_reply_label(model_id, name)}\"")
    note += "."
    if llm_node.privacy_level == "private":
        note += (f" No user but @{name} reads it until they share it "
                 f"with the others.")
    note += (f" Write it to @{name}: you can write about the others, but "
             f"do not address them.")
    if with_profile:
        note += (f" The profile and other personal context in the "
                 f"prompt above are @{name}'s.")
    return note + "]"


# Closes the prompt of a reply that reads only its thread (Circles,
# circles.LOORE_READS_THREAD).
ONLY_THIS_THREAD_NOTE = (
    "[For this reply you were given the entries above and nothing else: "
    "nobody's profile, memory, documents or other entries, and no tools. "
    "Do not guess what they might say. If an answer needs something that "
    "is not here, say what is missing.]")


# In the place of an entry of such a thread that the asker may not read any
# more, or of several in a row.
TAKEN_BACK_NOTICE = (
    "[Between the entry above and the one below, something was written that "
    "its writer has taken back. Its text was not given to you.]")


def _turn_still_readable(node_ids, placeholder_ids=()):
    """True while every alive node in *node_ids* lets AI read it (chat /
    train) and its owner's account allows AI, read from the database
    rather than the session's copies: an owner can change either setting
    while a turn runs (the account's None also holds for its entries when
    someone else asks in the same thread). An owner who started deleting
    the account since the thread was read (#269) is refused too: their
    entry was read with its text. *placeholder_ids*: the nodes the thread
    already held as "deleted" notices when it was read (no text sent)."""
    from backend.models import User
    from backend.utils.privacy import node_owner_id, owners_without_ai
    rows = (db.session.query(Node.id, Node.ai_usage, Node.human_owner_id,
                             Node.user_id, Node.node_type)
            .filter(Node.id.in_(list(node_ids)), Node.deleted_at.is_(None))
            .all())
    if not all(row.ai_usage in AI_ALLOWED for row in rows):
        return False
    owners = {node_owner_id(row) for row in rows}
    if owners_without_ai(owners):
        return False
    with_text = {node_owner_id(row) for row in rows
                 if row.id not in placeholder_ids} - {None}
    return not with_text or db.session.query(User.id).filter(
        User.id.in_(with_text), User.deleted_at.isnot(None)).first() is None


def _get_previous_source_mode(node_chain, user_id=None):
    """Find the source_mode of the most recent LLM node in the chain.

    With *user_id*, only that user's own replies count (the ones they
    asked for): the mode of another user's reply is theirs.

    Returns None if no previous LLM node has a stored source_mode
    (i.e. this is the first agentic turn in the thread).
    """
    for node in reversed(node_chain):
        if not node.tool_calls_meta:
            continue
        if (user_id is not None
                and (node.human_owner_id or node.user_id) != user_id):
            continue
        try:
            meta = json.loads(node.tool_calls_meta)
        except (json.JSONDecodeError, TypeError):
            continue
        for entry in meta:
            if entry.get("name") == "_mode":
                return entry.get("source_mode")
    return None


def _is_agentic_prompt(node_chain):
    """Check if this conversation has an agentic prompt (voice/textmode).

    Reads each node's prompt key via Node.get_prompt_key(): the stamped
    column (kept when a per-thread edit detaches the prompt reference),
    else the linked prompt's key for roots attached before the stamp.
    """
    return chain_has_agentic_prompt(node_chain)


def _reply_in_others_thread(llm_node, parent_node, node_chain, system_node,
                            user_id):
    """True for a reply other people can read, asked for in a thread
    whose root or prompt *user_id* does not own. Like the profile (#483:
    an AI reply in someone else's public thread uses no profile), the
    tools that read or write the user's own data stay out of it: it
    works with the thread alone. A private reply, and every reply in
    the user's own threads, keep them.

    The prompt is checked the way tools are turned on: every node of the
    chain whose prompt key is an agentic one (a prompt edited in its
    thread keeps its key after its prompt link is removed), and the
    linked prompt node *system_node*.

    Since every AI reply is created private (Peter, 2026-11-12;
    llm_nodes.create_llm_placeholder) and is shared only once it is
    written, a new reply never meets this rule. It stays as a second
    layer for a reply generated while it is not private: one created
    before that rule and queued or run again since."""
    if llm_node.privacy_level == "private":
        return False
    if system_node is not None and not node_is_users(system_node, user_id):
        return True
    if any(n.get_prompt_key() in AGENTIC_PROMPT_KEYS
           and not node_is_users(n, user_id) for n in node_chain):
        return True
    from backend.utils.thread_tree import thread_root_of
    root_id = thread_root_of([parent_node.id]).get(parent_node.id)
    root = db.session.get(Node, root_id) if root_id is not None else None
    if root is None:
        root = node_chain[0] if node_chain else parent_node
    return not node_is_users(root, user_id)


# Closes the prompt of a reply _reply_in_others_thread restricts, after
# the cached part: the prompt above it may describe tools and proposals
# the reply does not have.
OTHERS_THREAD_NOTE = (
    "[In this thread you have no tools and cannot make proposals: no "
    "archive search, no reading or writing of artifacts, and no todo, "
    "issue, feedback or share proposal (nothing you write here shows a "
    "button or saves anything). Answer from the conversation above.]")

# Closes every reply in a thread under a prompt without tools
# (session_helpers.TOOLLESS_PROMPT_KEYS: the first letters' private
# reflection, whose prompt says how to answer in voice): which mode the
# person is in. An agentic thread says the same through its mode notes.
TOOLLESS_MODE_NOTES = {
    "voice": ("[Mode: Voice. The person is speaking and hears your reply "
              "aloud.]"),
    "textmode": "[Mode: Text. The person is typing and reads your reply.]",
}


def _first_reflection_caps(owner_id, parent_node_id):
    """utils/free_period.reflection_caps for the reply's owner: the length
    cap in a first reflection before the start, else None. A failure to
    read it is logged and the reply goes on with the cap's settings
    (a thread without tools is a first reflection)."""
    try:
        from backend.utils.free_period import reflection_caps
        return reflection_caps(owner_id, parent_node_id)
    except Exception:  # noqa: BLE001 - the reply matters more
        logger.exception("First reflection caps failed for user %s",
                         owner_id)
        db.session.rollback()
        from backend.utils.free_period import caps_config
        return caps_config()


def _first_reflection_note(owner_id, parent_node_id):
    """utils/free_period.reflection_note, never in the way of a reply: a
    failure is logged and the reply goes on without the note."""
    try:
        from backend.utils.free_period import reflection_note
        return reflection_note(owner_id, parent_node_id)
    except Exception:  # noqa: BLE001 - the reply matters more than the note
        logger.exception("First reflection note failed for user %s",
                         owner_id)
        return None


def _find_pending_todo_draft(node_chain, user_id):
    """Walk the node chain to find a pending todo draft."""
    for node in reversed(node_chain):
        draft = Draft.query.filter_by(
            parent_id=node.id,
            user_id=user_id,
            label='todo_pending',
        ).first()
        if draft:
            return draft
    return None


def _find_pending_github_issue_draft(node_chain, user_id):
    """Walk the node chain to find a pending GitHub issue draft."""
    for node in reversed(node_chain):
        draft = Draft.query.filter_by(
            parent_id=node.id,
            user_id=user_id,
            label='github_issue_pending',
        ).first()
        if draft:
            return draft
    return None


def _find_pending_feedback_draft(node_chain, user_id):
    """Walk the node chain to find a pending feedback draft."""
    for node in reversed(node_chain):
        draft = Draft.query.filter_by(
            parent_id=node.id,
            user_id=user_id,
            label='feedback_pending',
        ).first()
        if draft:
            return draft
    return None


def _find_pending_share_draft(node_chain, user_id):
    """Walk the node chain to find a pending share draft (SHARE_V1)."""
    for node in reversed(node_chain):
        draft = Draft.query.filter_by(
            parent_id=node.id,
            user_id=user_id,
            label='share_pending',
        ).first()
        if draft:
            return draft
    return None


def _strip_share_fences(text):
    """Remove fenced :::share blocks — their bodies may legitimately
    contain ### headings, which must never trigger the other proposal
    detectors (todo/issue/feedback)."""
    return strip_share_fences(text)


def _detect_todo_proposal(text):
    """Check if LLM text contains todo proposal headings.

    Requires at least one task-specific heading (Completed, New Tasks,
    Priority). A standalone ### Note is not enough — it's too generic.
    """
    if not text:
        return False
    headings = [h.lower() for h in re.findall(
        r'^###\s+(.+)', _strip_share_fences(text), re.MULTILINE)]
    task_keywords = {'completed', 'new task', 'new tasks', 'priority'}
    return any(
        any(kw in h for kw in task_keywords) for h in headings
    )


def _detect_github_issue_proposal(text):
    """Check if LLM text contains GitHub issue proposal headings."""
    if not text:
        return False
    headings = [h.lower() for h in re.findall(
        r'^###\s+(.+)', _strip_share_fences(text), re.MULTILINE)]
    has_title = any(
        'issue title' in h or h.strip() == 'title' for h in headings)
    has_desc = any('description' in h for h in headings)
    return has_title and has_desc


def _detect_feedback_proposal(text):
    """Check if LLM text contains a feedback proposal heading.

    A single exact ``### Feedback`` heading marks the block the AI proposes to
    send to the team. Exact match (not substring) keeps it from firing on
    incidental prose like '### Feedback I've heard'."""
    if not text:
        return False
    headings = [h.strip().lower() for h in re.findall(
        r'^###\s+(.+)', _strip_share_fences(text), re.MULTILINE)]
    return any(h == 'feedback' for h in headings)


def _detect_share_proposal(text):
    """Check if LLM text contains a share proposal (SHARE_V1).

    The current syntax is a fenced ``:::share`` block (opening fence on its
    own line, optional type word after "share"); the legacy exact
    ``### Share`` heading is still detected so old conversation history —
    and models imitating it — keep working. Exact heading match (not
    substring) keeps it from firing on prose like '### Shared context'."""
    if not text:
        return False
    if re.search(r'^:::share\b', text, re.MULTILINE | re.IGNORECASE):
        return True
    headings = [h.strip().lower() for h in re.findall(
        r'^###\s+(.+)', text, re.MULTILINE)]
    return any(h == 'share' for h in headings)


def _note_artifact_content(licence, artifact):
    """Report an artifact whose content joins the payload (#326) by its
    own row's ai_usage. The saved-references digest counts the same way:
    by the ai_usage stamped on the version (Peter, 2026-10-01)."""
    licence.note_usage(artifact.ai_usage, f"the {artifact.kind} artifact",
                       row=artifact)


def _reads_todo(tr):
    """Whether a tool result read the user's todo list: read_artifact on
    kind 'todo' (#218), or a read_todo result (the tool before #218, still
    in older threads' tool_calls_meta)."""
    name = tr.get("name")
    return name == "read_todo" or (
        name == "read_artifact" and tr.get("kind") == TODO_KIND)


def _retrieval_injection_text(tr, user_id, with_labels=False, licence=None):
    """Build the context-injection string for a successful retrieval tool
    result (read_artifact / semantic_search / read_full), re-resolving the
    content fresh from the source row — content is never stored in
    tool_calls_meta. Re-checks ai_usage so a mid-session opt-out is honored,
    and for a saved reference, which has none of its own, the account's
    Default AI usage. Returns None if nothing is (still) available.

    Everything resolves as *user_id*, the user the reply is for: an
    artifact, a todo list or a saved reference only when it is theirs, an
    entry (read in full or a search match) only when they may open it.
    Callers pass only the user's own results (_scan_proposal_statuses);
    this keeps any other path from handing a model someone else's data.

    Everything returned here enters the payload after the chain decided
    the API key, so a pull reports to *licence* (a PayloadLicence, #325):
    a node by its own ai_usage, a saved reference as other people's
    writing, the user's own artifact or todo list by its row (#326; the
    placeholders report the same rows, see ContextUsage). None skips the
    report (callers that only render the text).

    *with_labels* renders each search match's short quote label ([A], [B])
    and tells the model to quote by label — only valid within the turn that
    assigned the labels (the loop). Cross-turn re-injection passes False and
    falls back to id-based quoting, since the label map died with its turn.
    """
    name = tr.get("name")
    if _reads_todo(tr):
        todo = UserTodo.query.get(tr.get("todo_id"))
        if (todo is None or todo.user_id != user_id
                or todo.ai_usage not in AI_ALLOWED):
            return None
        if licence is not None:
            licence.note_usage(todo.ai_usage, "the todo list", row=todo)
        return f"[Your current todo list:\n{todo.get_content()}]"
    if name == "read_artifact":
        # Deleted since the call (#603): "no longer available"
        # (stored_version reads live versions only).
        artifact = stored_version(tr.get("artifact_id"), user_id)
        if artifact is None or artifact.ai_usage not in AI_ALLOWED:
            return None
        # A digest read in an earlier turn is not given again while
        # "External references" is off (as read_artifact answers now).
        if _digest_kept_from_ai(artifact, user_id):
            return None
        if licence is not None:
            _note_artifact_content(licence, artifact)
        # The version, so a write after the read names it (#604).
        return (f"[Contents of artifact '{tr.get('kind', '?')}' · "
                f"v{version_number(artifact)}, which you requested:\n"
                f"{artifact.get_content()}]")
    if name == "read_full":
        # Re-resolve via the quote machinery (permission + ai_usage checks
        # built in; depth 1 — nested {quote:ID} stay as placeholders), as
        # the user the reply is for, not as the user the entry records.
        kind, ref_id = tr.get("kind"), tr.get("ref_id")
        if ref_id is None:
            return None
        if kind == "external":
            # The account's setting decides for a saved reference, also
            # when the read is delivered on a later turn after a switch
            # to None. One the window named opens as the read did.
            if (not tr.get("named_by_window")
                    and not account_allows_ai(User.query.get(user_id))):
                return None
            q_text, resolved = resolve_ext_quotes(
                "{quote_ext:%d}" % ref_id, user_id, for_llm=True)
            if licence is not None:
                licence.note_external(resolved, what="read reference")
        else:
            reader = User.query.get(user_id)
            q_text, resolved = resolve_quotes(
                "{quote:%d}" % ref_id, user_id, for_llm=True,
                max_depth=QUOTE_PULL_DEPTH,
                tz_name=reader.timezone if reader else None)
            if licence is not None:
                licence.note_nodes(resolved, what="read entry")
        if not resolved:
            return None
        if len(q_text) > MAX_QUOTE_PULL_CHARS:
            q_text = (q_text[:MAX_QUOTE_PULL_CHARS]
                      + "\n[…content truncated to fit the context window…]")
        what = "reference" if kind == "external" else "entry"
        how = ""
        if (kind == "external"
                and reference_id_from_name(tr.get("ref")) is not None):
            # Read by name: within the turn the name quotes it
            # (_canonicalize_quote_labels); a later turn's map may not
            # hold it, so there the absolute marker does.
            how = (f" To quote it, write {{quote:{reference_name(ref_id)}}}."
                   if with_labels else
                   f" To quote it, write {{quote_ext:{ref_id}}}.")
        return (f"[Full content of the {what} you asked to read "
                f"([{tr.get('ref', '?')}]):{how}\n{q_text}]")
    if name == "semantic_search":
        # Re-resolve each matched node from its id (content never stored in
        # meta); re-check ai_usage, soft-delete and the user's access at
        # injection time. These are PREVIEWS for triage — to read one in
        # full, the model quotes it (resolved by the loop's quote step).
        from backend.utils.privacy import can_user_access_node
        matches = tr.get("matches") or []
        lines = []
        for m in matches:
            node = Node.query.get(m.get("node_id"))
            # can_user_access_node also refuses a soft-deleted node.
            if (node is None or node.ai_usage not in AI_ALLOWED
                    or not can_user_access_node(node, user_id, as_ai=True)):
                continue
            text = (node.get_content() or "").strip()
            if not text:
                continue
            snippet = text[:800] + (
                "… (preview truncated)" if len(text) > 800 else "")
            stamp = (node.created_at.strftime("%Y-%m-%d")
                     if node.created_at else "?")
            score = m.get("score")
            pct = f" · {round(score * 100)}%" if score is not None else ""
            tag = (f"[{m['label']}] " if with_labels and m.get("label")
                   else "")
            if licence is not None:
                licence.note_usage(node.ai_usage, f"entry {node.id} preview",
                                   row=node)
                licence.note_nodes([node.id], what="entry preview")
            lines.append(
                f"- {tag}entry {node.id} · {stamp}{pct}: {snippet}")
        # Saved external references (imported tweets/bookmarks), with their
        # surfacing history and the user's own read mark as visible
        # metadata — the model weighs repetition itself; there is no
        # hardcoded cooldown. The read mark is set only by the user
        # (see ExternalItem.read_at), never by surfacing. The account's
        # setting decides for them, as when the search ran: a search
        # delivered on a later turn after a switch to None gives none.
        ext_matches = tr.get("ext_matches") or []
        if ext_matches and not account_allows_ai(User.query.get(user_id)):
            ext_matches = []
        for m in ext_matches:
            item = ExternalItem.query.get(m.get("item_id"))
            if item is None or item.user_id != user_id:
                continue
            text = (item.get_content() or "").strip()
            if not text:
                continue
            snippet = text[:800] + (
                "… (preview truncated)" if len(text) > 800 else "")
            stamp = (item.posted_at.strftime("%Y-%m-%d")
                     if item.posted_at else "?")
            score = m.get("score")
            pct = f" · {round(score * 100)}%" if score is not None else ""
            surfaced = ""
            if item.surfaced_count:
                last = (item.last_surfaced_at.strftime("%Y-%m-%d")
                        if item.last_surfaced_at else "?")
                surfaced = (f" · already surfaced {item.surfaced_count}x"
                            f" (last {last})")
            if item.read_at:
                surfaced += (" · marked read by the user "
                             f"({item.read_at.strftime('%Y-%m-%d')})")
            if item.feedback == "good":
                surfaced += " · the user rated this a good quote"
            elif item.feedback == "bad":
                surfaced += " · the user rated this a bad quote"
            tag = (f"[{m['label']}] " if with_labels and m.get("label")
                   else f"reference {item.id} · ")
            author = item.author_handle or item.source
            if item.author_handle and item.source not in BYLINE_SOURCES:
                author = f"@{author}"
            if licence is not None:
                licence.note_external([item.id], what="reference preview")
            lines.append(
                f"- {tag}saved reference by {author} · "
                f"{stamp}{pct}{surfaced}: {snippet}")
        if not lines:
            return None
        if with_labels:
            hint = (
                "previews, for triage. Read anything marked '(preview "
                "truncated)' with read_full before quoting or building on "
                "it. To QUOTE one in your final reply, reference it by its "
                "label, e.g. {quote:A} — it renders for the user as the "
                "full quoted entry or reference card (presentation only; "
                "it fetches nothing). Quote at most a couple, only what's "
                "actually relevant — quoting nothing is fine. In prose, "
                "refer to items by author or content, not by label")
        else:
            hint = (
                "previews only; to read an entry in full, reference it as "
                "{quote:<id>}, a saved reference as {quote_ext:<id>}. Use "
                "only if actually relevant")
        return (
            "[Semantic search results for "
            f"\"{tr.get('query', '')}\" — {hint}:\n"
            + "\n".join(lines) + "]")
    return None


def _retrieval_pin(tr):
    """(artifact_type, artifact_id) to pin on the interim node for a
    successful retrieval result, so the export references the exact version
    read. Returns (None, None) for unrecognized/unpinnable results."""
    if _reads_todo(tr):
        return ("todo", tr.get("todo_id"))
    if tr.get("name") == "read_artifact":
        return ("user_artifact", tr.get("artifact_id"))
    return (None, None)


# Spoken-friendly phrases for text-less tool rounds (voice reads the
# interim aloud). update_artifact is handled separately (names the kind).
ACTION_TOOL_LABELS = {
    "apply_todo_changes": "updating your todo list",
    "apply_github_issue": "filing the issue",
    "apply_feedback": "sending your feedback",
    "apply_share": "saving the share draft",
    "apply_errand": "writing the note",
}


def _join_natural(items):
    """["a"] → "a"; ["a", "b"] → "a and b"; ["a", "b", "c"] → "a, b and c"."""
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _is_proposal(text):
    """Whether *text* holds a proposal that the thread shows as a card
    (_auto_create_drafts)."""
    return any(found(text) for found in (
        _detect_todo_proposal, _detect_github_issue_proposal,
        _detect_feedback_proposal, _detect_share_proposal))


def _interim_fallback_text(tool_calls):
    """Fallback interim text for a TEXT-LESS tool round, naming what is
    actually happening — "(updating your memory and intentions…)" — instead
    of a generic "(on it…)". The model is prompted to write its own
    one-sentence acknowledgment alongside tool calls; this only covers the
    rounds where it didn't. Pure-retrieval rounds keep the established
    "(looking that up…)" byte-for-byte."""
    kinds = []
    actions = []
    has_retrieval = False
    for tc in tool_calls:
        name = tc.get("name")
        if name in RETRIEVAL_TOOLS:
            has_retrieval = True
        elif name == "update_artifact":
            kind = (tc.get("input", {}).get("kind") or "").strip().lower()
            kind = kind.replace("-", " ").replace("_", " ") or "an artifact"
            if kind not in kinds:
                kinds.append(kind)
        else:
            label = (ACTION_TOOL_LABELS.get(name)
                     or (name or "working").replace("_", " "))
            if label not in actions:
                actions.append(label)
    parts = []
    if kinds:
        parts.append("updating your " + _join_natural(kinds))
    parts.extend(actions)
    if not parts:
        return "(looking that up…)" if has_retrieval else "(on it…)"
    if has_retrieval:
        parts.append("looking that up")
    return "(" + ", ".join(parts) + "…)"


def _artifact_write_report(tr, user_id, licence=None, numbers=None,
                           known=None):
    """The system's answer to one update_artifact call (#604): what the
    next round of the same turn sees, and, replayed as the call's tool
    result, what every later turn of the thread sees. Without it the
    model has no access to its own write — its call's arguments are not
    kept and the inline copy predates the write — so it could not build
    on what it wrote, and a later edit quoting it would not match.

    A saved write names its version as the artifacts page numbers it
    ("'memory' updated to v13 (from v12)") and shows what it wrote: a
    unified diff against the previous version, or the full new text for
    a creation, for a rewrite whose diff is past
    ARTIFACT_ECHO_DIFF_THRESHOLD_CHARS, and when the previous version
    may not reach a model. A failed write gives its error.

    *known* (the history replay only) is the set of version ids whose
    full text the prompt already shows before this answer: the inline
    copies (_pinned_inline_versions) and the versions earlier answers
    showed. A diff is shown only against one of them; otherwise the
    answer is the full new text, as a diff against a version the model
    never saw (changed in another thread, by the user's hand, read in a
    turn whose read is not replayed, or written in a reply the user
    deleted) would leave that change out of every later turn while the
    version check accepts writes based on the new number. For the same
    reason a refusal that showed the current text in its turn replays it
    too, unless the prompt shows that version already, and a write
    recorded before writes kept their previous version names no number.
    Each answer adds the version it shows to *known*; in the turn's own
    next round (known=None) everything the model was shown is still in
    the prompt.

    Built from the stored version ids (content never sits in plaintext
    tool_calls_meta) and the chain before it, so one write reads the
    same bytes on every later turn and the cached prompt prefix keeps
    growing. A version the user has since kept away from AI (AI usage
    None), or that no longer exists, shows no text. The rows whose text
    the answer shows report to *licence* (#326). *numbers* caches
    version numbers within one prompt (artifact_versions.version_number).
    """
    def _note(row):
        if licence is not None:
            _note_artifact_content(licence, row)

    def _shown(row):
        if known is not None:
            known.add(row.id)

    if tr.get("status") == "pending_approval":
        number = tr.get("previous_version")
        stays = (f" '{tr.get('kind', '?')}' stays at v{number} until then."
                 if number else "")
        return (f"update_artifact: nothing was saved yet. "
                f"{HELD_FOR_APPROVAL_TEXT}{stays}")
    if tr.get("status") == "rejected":
        return f"update_artifact: {DECLINED_TEXT}"
    if tr.get("status") != "success":
        text = f"update_artifact failed — {tr.get('error', 'unknown error')}"
        if known is None:
            return text
        # In its turn the refusal came with the current text
        # (_artifact_current_text): the reason names that version.
        current = stored_version(tr.get("current_artifact_id"), user_id)
        if (current is None or current.ai_usage not in AI_ALLOWED
                or _digest_kept_from_ai(current, user_id)
                or current.id in known):
            return text
        _note(current)
        _shown(current)
        return (f"{text}\n\nCurrent text of '{current.kind}' · "
                f"v{version_number(current, numbers)}:\n"
                f"{current.get_content() or ''}")

    kind = tr.get("kind") or "?"
    prev_id = tr.get("previous_artifact_id")
    new = stored_version(tr.get("artifact_id"), user_id)
    if new is None:
        return f"'{kind}' was saved, but that version no longer exists."
    if "previous_artifact_id" not in tr:
        # Recorded before writes kept their previous version (an older
        # thread): no number, as there is no text to go with it.
        return f"'{kind}' was {'created' if tr.get('created') else 'updated'}."
    number = version_number(new, numbers)
    verb = "created as" if prev_id is None else "updated to"
    if new.ai_usage not in AI_ALLOWED:
        return (f"'{kind}' {verb} v{number}. That version is kept away "
                "from AI, so its text is not shown.")
    if _digest_kept_from_ai(new, user_id):
        # Its previous version is the same kind: no diff either.
        return (f"'{kind}' {verb} v{number}. External references are "
                "switched off, so its text is not shown.")
    new_text = new.get_content() or ""
    if prev_id is None:
        _note(new)
        _shown(new)
        return f"'{kind}' created as v{number}. Its text:\n{new_text}"
    previous = stored_version(prev_id, user_id)
    if previous is None or previous.ai_usage not in AI_ALLOWED:
        # A version AI may not read never reaches a diff (update_artifact
        # refuses to write over one; this keeps the answer safe on its
        # own, also when the user changes the setting later).
        _note(new)
        _shown(new)
        return f"'{kind}' updated to v{number}. Its full new text:\n{new_text}"
    head = (f"'{kind}' updated to v{number} "
            f"(from v{version_number(previous, numbers)})")
    if known is not None and previous.id not in known:
        # The prompt never showed the version this one was made from.
        _note(new)
        _shown(new)
        return f"{head}. Its full new text:\n{new_text}"
    diff = artifact_diff(previous.get_content() or "", new_text)
    if not diff:
        _shown(new)
        return f"{head}, with no changes."
    _note(new)
    _shown(new)
    if len(diff) > ARTIFACT_ECHO_DIFF_THRESHOLD_CHARS:
        # A rewrite this heavy reads clearer (and usually shorter) in full.
        return (f"{head}. The changes are large, so here is its full new "
                f"text:\n{new_text}")
    # The diff's context and removed lines are the previous version.
    _note(previous)
    return f"{head}. Changes:\n{diff}"


def _artifact_current_text(tr, user_id, licence=None):
    """The current text of the artifact a refused update_artifact call was
    aimed at, for the next round of the same turn (#604): the call named
    no version, or one that is not the latest (the artifact changed in
    another thread or by the user's hand), or its edits did not match.
    The model retries against this text in the same turn.

    Fetched from the row the refusal names by id (current_artifact_id),
    with the ai_usage check, and reported to *licence* (#326); the text
    is never stored. Later turns replay it with the refusal, from the
    same id, unless the prompt shows that version already
    (_artifact_write_report). Returns (text, row), or (None, None) when
    there is nothing to show."""
    if (tr.get("name") != "update_artifact"
            or tr.get("status") in ("success", "pending_approval",
                                    "rejected")):
        return None, None
    row = stored_version(tr.get("current_artifact_id"), user_id)
    if (row is None or row.ai_usage not in AI_ALLOWED
            or _digest_kept_from_ai(row, user_id)):
        return None, None
    if licence is not None:
        _note_artifact_content(licence, row)
    return (f"[Current text of '{row.kind}' · v{version_number(row)} — "
            f"base your retry on this version:\n{row.get_content() or ''}]",
            row)


def _replayed_write_blocks(node, writes, user_id, licence=None,
                           numbers=None, known=None):
    """The update_artifact calls of *node* (the user's own reply), as a
    later turn's history replays them (#604): one tool_use block per call
    to append after the reply's text, and one tool_result block per call
    for the user message that follows it. The result is the system's
    answer to the call (_artifact_write_report): neither the user's words
    nor the model's. Both providers take them on their native tool
    channel (llm_providers.responses_input for OpenAI).

    *writes* is [(index in the node's tool_calls_meta, entry)]. The call
    shows the input as stored, without the redacted content keys; its id
    is derived from the node and the index. *known* is the prompt's set
    of versions shown so far (see _artifact_write_report), updated in
    chain order. Everything depends only on the chain up to the node,
    the stored entries and the versions' rows, so the bytes are the same
    on every later turn and the cached prefix keeps growing. Nothing
    here reaches node content or speech."""
    calls, results = [], []
    for index, entry in writes:
        call_id = f"loore_{node.id}_{index}"
        stored_input = entry.get("input")
        shown = {k: v for k, v in (stored_input.items()
                                   if isinstance(stored_input, dict) else ())
                 if k not in _REDACTED_INPUT_KEYS}
        if "kind" not in shown and entry.get("kind"):
            shown["kind"] = entry["kind"]
        calls.append({"type": "tool_use", "id": call_id,
                      "name": "update_artifact", "input": shown})
        result = {"type": "tool_result", "tool_use_id": call_id,
                  "content": _artifact_write_report(
                      entry, user_id, licence=licence, numbers=numbers,
                      known=known)}
        if entry.get("status") not in ("success", "pending_approval",
                                       "rejected"):
            result["is_error"] = True
        results.append(result)
    return calls, results


# The inline artifact kinds and the placeholder each is shown by.
_INLINE_PLACEHOLDER_OF = {
    "memory": USER_MEMORY_PLACEHOLDER,
    "scratchpad": USER_SCRATCHPAD_PLACEHOLDER,
    "intentions": USER_INTENTIONS_PLACEHOLDER,
    "ai_preferences": USER_AI_PREFERENCES_PLACEHOLDER,
}


def _pinned_inline_versions(node, user_id, kinds):
    """Ids of the inline artifact versions the prompt shows from *node*'s
    own pins (#604): of *kinds*, each whose placeholder the node's text
    carries and whose pinned version AI may read. *node* is the one the
    render takes them from (the system node of a cached render, else the
    first node carrying the placeholder). A version the render takes
    otherwise (the latest, for a node without that pin) is not counted:
    counting too few only turns a replayed diff into the full text."""
    if node is None or not node_is_users(node, user_id):
        return set()
    text = node.get_content() or ""
    pins = node.get_user_artifacts()
    ids = set()
    for kind in kinds:
        row = _own_pin(pins.get(kind), user_id)
        if (row is not None and row.ai_usage in AI_ALLOWED
                and _INLINE_PLACEHOLDER_OF[kind] in text):
            ids.add(row.id)
    return ids


def _export_budget_for_limit(export_content, prompt_tokens, prompt_chars,
                             limit, config):
    """The {user_export} budget (stored units) that brings a prompt of
    *prompt_tokens* under the thread limit (#648), or None when the
    archive cannot shrink enough: the rest of the prompt alone is at the
    limit. The archive's share of the tokens is its share of the
    prompt's characters; the excess (to RETRY_SAFETY_FACTOR of the
    limit) comes off the archive alone, so one rebuild fits, where
    scaling the whole budget by limit / prompt took several."""
    if not export_content or not prompt_chars:
        return None
    safety = config.get("RETRY_SAFETY_FACTOR", 0.99)
    export_tokens = prompt_tokens * len(export_content) / prompt_chars
    room = export_tokens - (prompt_tokens - limit * safety)
    if room <= 0 or export_tokens <= 0:
        return None
    budget = int(approximate_token_count(export_content)
                 * room / export_tokens)
    return budget if budget > 0 else None


# What _fit_read_list found. *text*, *stats*, *refs*: the list to send
# (the render itself when all of it fits) and its numbering; *counted*:
# the whole prompt's tokens when they were counted on this machine (an
# o200k model), else None; *rest*: the Size of the prompt without the
# list, set when not even one tweet fits (text is None then).
ReadFit = namedtuple("ReadFit", "text stats refs counted rest")


def _text_block_holding(messages, text):
    """The first content block of *messages* whose text holds *text*."""
    if not text:
        return None
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if (isinstance(block, dict) and isinstance(block.get("text"), str)
                    and text in block["text"]):
                return block
    return None


def _fit_read_list(messages, tweets_text, stats, refs, model_id, config,
                   estimate, fit=None, prior="tweets"):
    """Fit a read's list of tweets to its prompt (#717), in *messages* as
    assembled: the newest of the render's tweets (*tweets_text*, *stats*,
    *refs*) that fit glean_prompt_budget with the rest of the prompt (the
    thread, the instructions, the profile, the intentions, the closing
    turn). The list is replaced in its message's block when only part of
    it fits; a list that fits whole is left byte for byte as it is.

    How it counts, with no billed call: on an o200k model (GPT Luna and
    the other OpenAI models) every part is counted with tiktoken's
    o200k_base on this machine (tokens.local_token_counter), the framing
    as LLMProvider.count_tokens counts it; on any other model the rest is
    *estimate*d as the thread limit estimates a prompt (a function
    messages -> thread_size.Size) and the tweets at the tweets prior, the
    upper end of what was measured, so the list errs short. On Haiku 5.5
    that estimate is what keeps a Glean under its 100k price step (the
    budget there, #733): the claude_new prior counts a character of the
    list at 0.775 tokens, 1.5 to 2.2 times what Claude's tokenizer is
    expected to make of it (test_glean_price_step has the numbers).

    *fit* and *prior* serve the news glean's list (NEWS_GLEAN_V1): the
    function that keeps the newest entries that fit
    (news_glean.newest_news_that_fit; default the tweets',
    community_archive.newest_that_fit) and the TOKENS_PER_UNIT_PRIOR row
    its text is counted at off o200k ("threads": articles are prose)."""
    from backend.llm_providers import message_text
    from backend.utils import community_archive as ca
    from backend.utils.thread_size import CHARS_PER_UNIT
    from backend.utils.tokens import (
        TOKENS_PER_UNIT_PRIOR, local_token_counter, tokenizer_family,
    )
    unchanged = ReadFit(tweets_text, stats, refs, None, None)
    # Matched without its final newline: the prompt's block may have lost
    # it (system_block_text strips the end of a system block).
    listed = (tweets_text or "").rstrip()
    block = _text_block_holding(messages, listed)
    budget = glean_prompt_budget(model_id, config)
    if block is None or not budget:
        return unchanged
    counter = local_token_counter(model_id)

    def count_messages():
        return sum(counter(message_text(m)) + 4 for m in messages)

    assembled = block["text"]
    block["text"] = assembled.replace(listed, "", 1)
    try:
        rest = estimate(messages)
        if counter is not None:
            rest = rest._replace(tokens=count_messages(), certain=True)
    finally:
        block["text"] = assembled
    if counter is not None:
        count = counter
    else:
        per_char = (TOKENS_PER_UNIT_PRIOR[prior][tokenizer_family(model_id)]
                    / CHARS_PER_UNIT)

        def count(text):
            return int(math.ceil(len(text or "") * per_char))
    fitted = (fit or ca.newest_that_fit)(tweets_text, stats, refs,
                                         budget - rest.tokens, count)
    if fitted is None:
        return ReadFit(None, None, None, None, rest)
    text, stats, refs = fitted
    if text is not tweets_text:
        block["text"] = assembled.replace(listed, text.rstrip(), 1)
    return ReadFit(text, stats, refs,
                   count_messages() if counter is not None else None, None)


def _counted_prompt_tokens(model_id, messages, tools, api_keys, size):
    """The prompt's tokens as the provider counts them, for a thread size
    estimate that is not certain (#648): LLMProvider.count_tokens (the
    free count endpoint on Anthropic, tiktoken on OpenAI; not a billed
    call), plus the tool definitions at the estimate's tokens per
    character (the count helper takes messages only). None when counting
    is not possible: the estimate then decides."""
    count = getattr(LLMProvider, "count_tokens", None)
    if count is None:
        return None
    try:
        counted = count(model_id, messages, api_keys)
    except Exception:
        logger.warning("Thread size count failed for %s; the estimate "
                       "decides", model_id, exc_info=True)
        return None
    if not isinstance(counted, int) or isinstance(counted, bool):
        return None
    if tools and size.chars:
        per_char = size.tokens / size.chars
        counted += int(len(json.dumps(tools, sort_keys=True, default=str))
                       * per_char)
    return counted


def _messages_text(messages):
    """The text of every block of *messages*, for the size log: text
    blocks, and the tool channel's answers (#604)."""
    parts = []
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            parts.append(str(content or ""))
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            text = block.get("text")
            if text is None and isinstance(block.get("content"), str):
                text = block["content"]
            parts.append(text or "")
    return "".join(parts)


def _prefetch_replayed_versions(node_chain, user_id):
    """Unwrap, in one concurrent batch, the keys of the artifact versions
    the history replays (#604): each earlier write of the user's own
    shows a diff of two versions, and on a cold worker each one decrypted
    alone is a KMS call in sequence (as for the chain's nodes,
    _load_node_chain)."""
    ids = set()
    for node in node_chain:
        if not node.tool_calls_meta or not node_is_users(node, user_id):
            continue
        try:
            meta = json.loads(node.tool_calls_meta)
        except (json.JSONDecodeError, TypeError):
            continue
        for entry in meta if isinstance(meta, list) else ():
            if (isinstance(entry, dict)
                    and entry.get("name") == "update_artifact"
                    and entry.get("status") == "success"):
                ids.update(i for i in (entry.get("artifact_id"),
                                       entry.get("previous_artifact_id"))
                           if i)
    if not ids:
        return
    from backend.utils.encryption import prefetch_deks
    rows = UserArtifact.live().filter(
        UserArtifact.id.in_(ids), UserArtifact.user_id == user_id).all()
    prefetch_deks(row.content for row in rows)


# What a call kept for the user's approval answers (tool_approvals, Peter
# 2026-11-12), and one the user declined.
HELD_FOR_APPROVAL_TEXT = (
    "This thread holds text the user didn't write, so this call waits for "
    "their approval: nothing is done until they approve it. Tell them what "
    "you proposed; Loore asks them.")
DECLINED_TEXT = "The user declined it; nothing was done."


def _action_result_text(tr):
    """One-line result string injected back to the model for a NON-retrieval
    tool result, so the loop can continue after action tools too: the model
    sees its side effect land (or fail) before writing the answer the user
    actually reads/hears. A saved update_artifact write is answered by
    _artifact_write_report instead (its version and what it wrote)."""
    name = tr.get("name")
    status = tr.get("status")
    if status == "pending_approval":
        return f"[{name}: {HELD_FOR_APPROVAL_TEXT}]"
    if status == "rejected":
        return f"[{name}: {DECLINED_TEXT}]"
    if status == "success":
        if name == "apply_todo_changes":
            return ("[apply_todo_changes: merge started in the background; "
                    "it will finish shortly.]")
        if name == "apply_github_issue":
            if tr.get("summary"):
                return f"[apply_github_issue: {tr['summary']}]"
            return (f"[apply_github_issue: issue "
                    f"#{tr.get('issue_number')} created — "
                    f"{tr.get('issue_url')}]")
        if name == "apply_feedback":
            return "[apply_feedback: feedback sent to the team.]"
        if name == "apply_share":
            return "[apply_share: share saved as a private draft.]"
        if name == "apply_errand":
            return ("[apply_errand: the note is being written. The user "
                    "finds it on the screen, under your offer, reads it and "
                    "sends it themselves. Nothing has gone out.]")
        return f"[{name}: done.]"
    if status == "ignored":
        return (f"[{name}: not a tool — write the proposal as a heading "
                f"in your reply instead.]")
    return f"[{name} failed — {tr.get('error', 'unknown error')}]"


def _intro_verdicts(reply_ids, user_id):
    """{item_id: 'good' | 'bad'}: the user's verdicts on Loore's intro to
    each pick (FeedPick.intro_verdict, #502) of the read replies
    *reply_ids*, the latest where a tweet was picked twice. Values only:
    the intros are in the thread already, as the model wrote them."""
    if not reply_ids:
        return {}
    from backend.models import FeedPick
    rows = (FeedPick.query
            .filter(FeedPick.node_id.in_(list(reply_ids)),
                    FeedPick.user_id == user_id,
                    # A news glean's picks ('news') have intros too.
                    FeedPick.kind.in_(("read", "news")),
                    FeedPick.intro_verdict.in_(("good", "bad")))
            .order_by(FeedPick.intro_verdict_at.asc(), FeedPick.id.asc())
            .all())
    return {r.external_item_id: r.intro_verdict for r in rows}


def _reference_marks_note(item_ids, user_id, labels=None, intro_verdicts=None):
    """The user's own marks on references the assistant quoted earlier in
    this thread, as one bracketed note for the synthetic final user
    message. Assistant turns keep their raw {quote_ext:ID} markers (they
    are the model's own output and part of the cached prefix), so this is
    the only place a continued conversation learns whether the user read
    the pick and how they rated it. A reference is named as the model
    sees it: by its id where its turn shows the raw marker, and by
    *labels* ({item_id: ca_feed.pick_label}) for a read reply's picks,
    which the model sees by author and text with no number
    (ca_feed.render_read_reply_for_model). Handles and marks, and for a
    pick the opening of the tweet its turn already quotes in full, so
    nothing here adds to what bears on the API key (#325). Returns None
    when nothing is marked.

    *intro_verdicts* ({item_id: 'good' | 'bad'}, _intro_verdicts) are the
    user's verdicts on the quote-tweet the model wrote above a pick (the
    gleaning's "intro", #502), so a later Glean can adjust how it writes
    them (Peter, 2026-10-14). The verdict only: the quote-tweet itself
    is in the thread above.
    """
    labels = labels or {}
    intro_verdicts = intro_verdicts or {}
    if not item_ids:
        return None
    seen = []
    for iid in item_ids:
        if iid not in seen:
            seen.append(iid)
    items = ExternalItem.query.filter(
        ExternalItem.id.in_(seen), ExternalItem.user_id == user_id).all()
    by_id = {it.id: it for it in items}
    marked, unmarked = [], 0
    for iid in seen:
        it = by_id.get(iid)
        if it is None:
            continue
        parts = []
        if it.read_at:
            parts.append(f"read {it.read_at.strftime('%Y-%m-%d')}")
        if it.feedback in ("good", "bad"):
            parts.append(f"rated a {it.feedback} quote")
        if intro_verdicts.get(iid) in ("good", "bad"):
            parts.append("rated your quote-tweet introducing it "
                         + intro_verdicts[iid])
        if not parts:
            unmarked += 1
            continue
        if iid in labels:
            marked.append(f"{labels[iid]} — " + ", ".join(parts))
            continue
        who = it.author_handle or it.source
        if it.author_handle and it.source not in BYLINE_SOURCES:
            who = f"@{who}"
        marked.append(f"reference {it.id} ({who}) — " + ", ".join(parts))
    if not marked:
        return None
    note = ("[The user's marks on references you quoted in this thread: "
            + "; ".join(marked) + ".")
    if unmarked:
        note += " A quoted reference not listed here is unread and unrated."
    return note + "]"


def _scan_proposal_statuses(node_chain, user_id, licence=None):
    """Walk all nodes and collect proposal/tool status notes to inject.

    Refreshes each node from the DB (the merge task may have updated
    tool_calls_meta asynchronously). Returns (notes_list, nodes_to_mark)
    where nodes_to_mark is a list of (node, tool_name) tuples whose
    status_reported flag should be set after a successful LLM call.
    A retrieval delivered here reports its pull to *licence* (#325).

    Only *user_id*'s own nodes take part, those they wrote or (an AI
    reply) asked for: the results and outcomes on someone else's node in
    the chain (their AI reply in a public thread) are theirs, so they are
    neither delivered into this reply nor marked reported by it.
    """
    notes = []
    to_mark = []
    for node in node_chain:
        if (not node.tool_calls_meta
                or (node.human_owner_id or node.user_id) != user_id):
            continue
        # Refresh from DB to pick up async merge updates
        db.session.refresh(node)
        if not node.tool_calls_meta:
            continue
        try:
            meta = json.loads(node.tool_calls_meta)
        except (json.JSONDecodeError, TypeError):
            continue
        for entry in meta:
            name = entry.get("name")
            reported = entry.get("status_reported")

            if name == "propose_errand":
                if entry.get("apply_status") == "completed" and not reported:
                    notes.append(
                        f"[errand offered in {node.id}: the user had the note "
                        "written. It goes out only when they send it; what it "
                        "brings back appears in this conversation under "
                        "\"What came back\".]")
                    to_mark.append((node, name))

            elif name in ("propose_todo", "propose_github_issue",
                          "propose_feedback", "propose_share"):
                status = entry.get("apply_status")
                tag = {
                    "propose_todo": "todo-proposal",
                    "propose_github_issue": "issue-proposal",
                    "propose_feedback": "feedback-proposal",
                    "propose_share": "share-proposal",
                }[name]
                if status == "started":
                    notes.append(
                        f"[{tag}:{node.id}: merge in progress.]"
                    )
                elif status == "completed" and not reported:
                    notes.append(
                        f"[{tag}:{node.id}: applied successfully.]"
                    )
                    to_mark.append((node, name))
                elif status == "failed" and not reported:
                    err = entry.get("apply_error", "unknown error")
                    notes.append(
                        f"[{tag}:{node.id}: failed — {err}.]"
                    )
                    to_mark.append((node, name))

            elif name == "update_artifact" and not reported:
                if entry.get("status") == "success":
                    kind = entry.get("kind", "?")
                    verb = ("created" if entry.get("created")
                            else "updated")
                    notes.append(f"[Artifact '{kind}' was {verb}.]")
                else:
                    # A silent failure reads as success to the model.
                    notes.append(_action_result_text(entry))
                to_mark.append((node, name))

            elif (name in ACTION_TOOL_LABELS and entry.get("approval")
                    and not reported):
                # A call the user approved or declined after its turn
                # (tool_approvals): its outcome, once.
                notes.append(_action_result_text(entry))
                to_mark.append((node, name))

            elif name in RETRIEVAL_TOOLS and not reported:
                # Cross-turn delivery (voice / single-shot): the retrieval
                # ran last turn; inject the content now. Text mode resolves
                # these within the same turn (the loop marks them reported),
                # so this path only fires for the single-shot modes.
                if entry.get("status") == "success":
                    # Re-resolved fresh from the encrypted row — content is
                    # never stored in tool_calls_meta.
                    text = _retrieval_injection_text(
                        entry, user_id, licence=licence)
                    if text is not None:
                        notes.append(text)
                else:
                    err = entry.get("error", "unknown error")
                    notes.append(f"[{name} failed — {err}]")
                to_mark.append((node, name))

    return notes, to_mark


def _mark_status_reported(to_mark):
    """Set status_reported=true on proposal entries after LLM success."""
    for node, tool_name in to_mark:
        try:
            meta = json.loads(node.tool_calls_meta)
            for entry in meta:
                if entry.get("name") == tool_name:
                    entry["status_reported"] = True
            node.tool_calls_meta = json.dumps(meta)
        except (json.JSONDecodeError, TypeError):
            pass


def _supersede_old_proposals(node_chain, tool_name, exclude_node_id,
                             user_id):
    """Mark old pending_approval proposals as superseded.

    Only supersedes entries matching *tool_name* (scoped by type), and
    only on replies that belong to *user_id*, the user whose new proposal
    replaces them: in a thread other people reply in, their proposals
    are theirs to accept or leave, and a new proposal for this user
    changes none of them. Proposals already in 'started' or later states
    are left alone.
    """
    for node in node_chain:
        if node.id == exclude_node_id or not node.tool_calls_meta:
            continue
        if not node_is_users(node, user_id):
            continue
        try:
            meta = json.loads(node.tool_calls_meta)
        except (json.JSONDecodeError, TypeError):
            continue
        changed = False
        for entry in meta:
            if (entry.get("name") == tool_name
                    and entry.get("apply_status") == "pending_approval"):
                entry["apply_status"] = "superseded"
                changed = True
        if changed:
            node.tool_calls_meta = json.dumps(meta)


def _auto_create_drafts(llm_text, llm_node, node_chain, user_id,
                        read_ids=()):
    """Auto-detect proposals in LLM text and create draft flags.

    *read_ids*: the entries whose text the reply was given, those that its
    session quotes among them.

    Returns list of auto-created draft metadata (same shape as tool results)
    so the frontend can show accept buttons.
    """
    results = []

    if _detect_todo_proposal(llm_text):
        # Skip if a draft already exists on this node (e.g. from a
        # stale update_todo tool call that was also processed)
        already = Draft.query.filter_by(
            parent_id=llm_node.id, user_id=user_id,
            label='todo_pending',
        ).first()
        if not already:
            existing = _find_pending_todo_draft(node_chain, user_id)
            draft = Draft(
                user_id=user_id,
                parent_id=llm_node.id,
                label='todo_pending',
            )
            draft.set_content("")
            db.session.add(draft)
            db.session.flush()
            if existing:
                db.session.delete(existing)
                db.session.flush()
            # Supersede old pending_approval update_todo proposals
            _supersede_old_proposals(
                node_chain, "propose_todo", llm_node.id, user_id)
            results.append({
                "name": "propose_todo",
                "status": "success",
                "draft_id": draft.id,
                "apply_status": "pending_approval",
            })

    if _detect_github_issue_proposal(llm_text):
        already = Draft.query.filter_by(
            parent_id=llm_node.id, user_id=user_id,
            label='github_issue_pending',
        ).first()
        if not already:
            existing = _find_pending_github_issue_draft(
                node_chain, user_id)
            draft = Draft(
                user_id=user_id,
                parent_id=llm_node.id,
                label='github_issue_pending',
            )
            draft.set_content("")
            db.session.add(draft)
            db.session.flush()
            if existing:
                db.session.delete(existing)
                db.session.flush()
            # Supersede old pending_approval issue proposals
            _supersede_old_proposals(
                node_chain, "propose_github_issue", llm_node.id, user_id)
            results.append({
                "name": "propose_github_issue",
                "status": "success",
                "draft_id": draft.id,
                "apply_status": "pending_approval",
            })

    if _detect_feedback_proposal(llm_text):
        already = Draft.query.filter_by(
            parent_id=llm_node.id, user_id=user_id,
            label='feedback_pending',
        ).first()
        if not already:
            existing = _find_pending_feedback_draft(node_chain, user_id)
            draft = Draft(
                user_id=user_id,
                parent_id=llm_node.id,
                label='feedback_pending',
            )
            draft.set_content("")
            db.session.add(draft)
            db.session.flush()
            if existing:
                db.session.delete(existing)
                db.session.flush()
            # Supersede old pending_approval feedback proposals
            _supersede_old_proposals(
                node_chain, "propose_feedback", llm_node.id, user_id)
            results.append({
                "name": "propose_feedback",
                "status": "success",
                "draft_id": draft.id,
                "apply_status": "pending_approval",
            })

    # Share proposals only exist where SHARE_V1 is enabled — with the flag
    # off the prompt guidance isn't injected either, so stray :::share
    # blocks in prose must not grow a Save button that would 404.
    if (_share_enabled_for_user(user_id)
            and _detect_share_proposal(llm_text)):
        already = Draft.query.filter_by(
            parent_id=llm_node.id, user_id=user_id,
            label='share_pending',
        ).first()
        if not already:
            existing = _find_pending_share_draft(node_chain, user_id)
            draft = Draft(
                user_id=user_id,
                parent_id=llm_node.id,
                label='share_pending',
            )
            draft.set_content("")
            db.session.add(draft)
            db.session.flush()
            if existing:
                db.session.delete(existing)
                db.session.flush()
            # Supersede old pending_approval share proposals
            _supersede_old_proposals(
                node_chain, "propose_share", llm_node.id, user_id)
            results.append({
                "name": "propose_share",
                "status": "success",
                "draft_id": draft.id,
                "apply_status": "pending_approval",
            })

    # An errand (A.240) only where the prompt has its guidance, and none
    # where a note would be written from other people's words in a shared
    # thread (Circles): errands.refusal, errand_private._context.
    from backend.utils import errands
    from backend.utils.circles import among_others
    if (errands_offered(flask_app.config, user_id)
            and errands.offer_in(llm_text)
            and not among_others(llm_node, user_id)
            and not others_circle_writing_ids(read_ids, user_id)):
        waiting = Draft.query.filter(
            Draft.user_id == user_id, Draft.label == errands.OFFER_LABEL,
            Draft.parent_id.in_([n.id for n in node_chain] + [llm_node.id]),
        ).all()
        if all(d.parent_id != llm_node.id for d in waiting):
            for old in waiting:
                db.session.delete(old)
            draft = Draft(user_id=user_id, parent_id=llm_node.id,
                          label=errands.OFFER_LABEL)
            draft.set_content("")
            db.session.add(draft)
            db.session.flush()
            _supersede_old_proposals(
                node_chain, errands.OFFER_TOOL, llm_node.id, user_id)
            results.append({
                "name": errands.OFFER_TOOL,
                "status": "success",
                "draft_id": draft.id,
                "apply_status": "pending_approval",
            })

    return results


# Tool-input keys that carry free-text user content. These are stripped
# before the input is persisted to the ``tool_calls_meta`` column: the
# content is already stored encrypted in its own row (UserArtifact /
# UserFeedback / Draft), and the node keeps no second copy of it. The
# cross-turn scan, the frontend and exports key on other fields; the
# replay of an update_artifact call in later turns (#604) shows its input
# without the redacted keys, and the answer to it shows what the write
# changed, from the stored version ids.
_REDACTED_INPUT_KEYS = {"content", "updated_content", "edits"}
_REDACTED = "[redacted]"


def _base_version_error(inp, kind, latest_number):
    """Why an update_artifact call may not save, judged by the version it
    names, or None (#604). *latest_number* is the number of the kind's
    latest version, 0 when it has none.

    A change to an existing artifact names the version it is based on
    (base_version). When that is not the latest one, the artifact changed
    since the model's copy (in another thread, by the user's hand, or by
    an earlier write) and saving would drop that change, so nothing is
    saved: edits are refused too, even ones that would still apply
    (Peter, 2026-11-06). The next round of the turn gets the current text
    (_artifact_current_text). Creating an artifact needs no base_version;
    a call naming a version of an artifact that has none is refused, so a
    stale copy can't bring back an artifact that is gone."""
    raw = inp.get("base_version")
    base = parse_version(raw)
    if latest_number == 0:
        if base:
            return (f"'{kind}' has no versions, so there is no v{base}. "
                    "Nothing was saved. To create it, send updated_content "
                    "without base_version.")
        return None
    if raw is None or raw == "":
        return (f"base_version is missing: name the version of '{kind}' "
                f"your change is based on. '{kind}' is now "
                f"v{latest_number}. Nothing was saved.")
    if base is None:
        return (f"base_version {raw!r} is not a version number. '{kind}' "
                f"is now v{latest_number}. Nothing was saved.")
    if base < latest_number:
        return (f"'{kind}' changed since v{base}, now v{latest_number}. "
                "Nothing was saved.")
    if base > latest_number:
        return (f"'{kind}' has no v{base}; it is at v{latest_number}. "
                "Nothing was saved.")
    return None


def _read_copy_error(copies, previous, kind, number):
    """Why an update_artifact call based on *previous* (the latest version,
    v*number*, which its base_version names) may not save, judged by the
    text the model was given (utils/artifact_copies), or None. A tick or a
    "+" on the artifacts page edits that version in place and keeps its
    number: a write based on the text from before would put that text
    back. Edits are refused too, as for a changed number (Peter,
    2026-11-06)."""
    if copies is None or previous is None:
        return None
    if not copies.knows(previous):
        return (f"You have not been given the text of '{kind}' "
                f"v{number}. Nothing was saved.")
    if copies.changed(previous):
        return (f"'{kind}' v{number} was edited by the user since you "
                "read it (an edit on the artifacts page, such as a ticked "
                "box, keeps the version number). Nothing was saved.")
    return None


def _locked_latest(user_id, kind, row):
    """*row* (the latest version of *kind*) read again and locked until the
    turn's next commit, so a tick on the artifacts page (which locks the
    row too) can't land between this check and the write; asked again
    under the lock, for a version added in between."""
    for _ in range(2):
        row = UserArtifact.query.filter_by(id=row.id) \
            .populate_existing().with_for_update().one()
        newest = UserArtifact.latest_for(user_id, kind)
        if newest is None or newest.id == row.id:
            return newest
        row = newest
    return row


def _resolve_artifact_write(inp, previous):
    """Resolve the new full text for an update_artifact call.

    Two write modes: `updated_content` (full replacement — required for
    creation, right for heavy rewrites) or `edits` (targeted exact-match
    {old_text, new_text} replacements against the current version —
    cheaper and faster for small changes). If both are passed the full
    text wins (it's already complete). Edits are all-or-nothing: any
    failing edit aborts the call before anything is written, with an
    error that steers the model to fix the anchor or fall back to
    updated_content.

    Returns (new_text, None) on success or (None, error_message).
    """
    updated_content = inp.get("updated_content")
    if updated_content:
        return updated_content, None
    edits = inp.get("edits")
    if not edits:
        return None, ("Pass updated_content (the full new text) or edits "
                      "(a list of {old_text, new_text} replacements).")
    if previous is None:
        return None, ("No existing artifact to edit — pass "
                      "updated_content with the full text to create it.")
    # Shared with the todo merge (utils/todo_merge_edits.py).
    return apply_text_edits(
        previous.get_content() or "", edits, marked=True,
        not_found_hint=(", or send updated_content with the full new "
                        "text instead"))


def _redact_tool_input(inp):
    """Return a copy of a tool-call input with free-text content removed,
    safe to persist to the tool_calls_meta column."""
    if not isinstance(inp, dict):
        return inp
    return {
        k: (_REDACTED if k in _REDACTED_INPUT_KEYS else v)
        for k, v in inp.items()
    }


def _written_from(licence, llm_node, node_chain, previous=None,
                  user_id=None):
    """The mark of a tool write of this turn (privacy.written_input):
    X_API_INPUT when it is written from X API posts (#689), CIRCLE_INPUT
    when from another person's writing in a shared thread, else None (an
    errand's pages mark entries only, not what the person had written into
    a list or memory, as a glean's tweets don't: Peter, 2026-09-29). From
    what the turn's payload took in (*licence*, None when the call runs
    later, on approval), what the reply that made the call was marked with
    when it was finalized, the chain's own marks and its other people's
    shared writing (for *user_id*, the requester), and the version the
    write replaces (update_artifact rewrites the whole text)."""
    from backend.utils.privacy import (
        others_circle_writing, unlicensed_input, written_input)
    kinds = set(chain_inputs(node_chain))
    if licence is not None:
        kinds |= licence.inputs
    for row in (llm_node, previous):
        kind = unlicensed_input(row) if row is not None else None
        if kind:
            kinds.add(kind)
    if others_circle_writing(node_chain, user_id):
        kinds.add(CIRCLE_INPUT)
    return written_input(kinds)


def _execute_tool_calls(tool_calls, llm_node, node_chain, user_id,
                        quote_labels=None, client=None, hold=None,
                        licence=None, copies=None, window_references=None):
    """Execute tool calls and return metadata list. *quote_labels* is the
    turn's label map ({label: ("node"|"external", id)}) so read_full can
    resolve a search-result label; None outside the retrieval loop.
    *window_references* are the ids of the saved references this call's
    recent raw window names (the map is seeded from them; reads during
    the turn add to the map only); None: the window names none.
    *client* is the app the turn was asked from ('ios' / 'web' / None,
    utils/client_platform): an issue apply_github_issue files gets it as
    its platform label.

    *hold* (tool_approvals.ApprovalHold): when present, a call that writes
    the user's data directly (tool_approvals.DIRECT_WRITE_TOOLS) is
    checked as usual and then kept for the user's approval instead of
    run: its entry says "pending_approval" (Peter, 2026-11-12). A call
    the checks refuse fails as before; nothing is kept for it.

    *licence* (the turn's PayloadLicence): whether a write is marked as
    written from X API posts (_written_from, #689). None on approval: the
    reply's own mark is used.

    *copies* (utils/artifact_copies.ArtifactCopies): the artifact texts
    the model was given. An update_artifact call is then also refused when
    the version it is based on was edited in place since (_read_copy_error),
    and a saved write adds its version. None (callers outside a turn):
    the version number alone decides, as before."""
    tool_results = []

    for tc in tool_calls:
        name = tc["name"]
        inp = tc.get("input", {})
        # Persisted to tool_calls_meta — redact free-text content
        # (handlers below read the live ``inp``, which keeps the real values).
        result = {"name": name, "input": _redact_tool_input(inp)}

        try:
            if name == "apply_todo_changes":
                # Only on the user's own live proposal (utils/proposals).
                draft = _find_pending_todo_draft(node_chain, user_id)
                proposal_node = (Node.query.get(draft.parent_id)
                                 if draft else None)
                if not is_own_live_proposal(
                        proposal_node, user_id, "todo_pending"):
                    result["status"] = "error"
                    result["error"] = "No pending todo changes found"
                else:
                    # Kick off async background merge using the
                    # proposal node (where the draft originated)
                    from backend.routes.todo import (
                        TODO_MERGE_RUNNING_MESSAGE, _start_todo_merge,
                        todo_merge_refusal,
                    )
                    # The merge sends the todo list and the proposal to a
                    # model: not where AI may not read them. The proposal
                    # stays pending; the model passes the message on.
                    refusal = todo_merge_refusal(user_id, proposal_node)
                    if refusal is not None:
                        result["status"] = "error"
                        result["error"] = refusal
                    elif hold:
                        result.update(hold.hold(
                            name, inp, llm_node, user_id,
                            proposal_draft_id=draft.id))
                    else:
                        task_id = _start_todo_merge(
                            draft, proposal_node, user_id,
                            confirm_node_id=llm_node.id,
                        )
                        if task_id is None:
                            # Another request started this merge.
                            result["status"] = "error"
                            result["error"] = TODO_MERGE_RUNNING_MESSAGE
                        else:
                            result["status"] = "success"
                            result["apply_task_id"] = task_id

            elif name == "apply_github_issue":
                draft = _find_pending_github_issue_draft(
                    node_chain, user_id
                )
                if not draft:
                    result["status"] = "error"
                    result["error"] = "No pending GitHub issue found"
                else:
                    # The LLM node that proposed the issue: only the
                    # user's own live proposal (utils/proposals).
                    origin_node = Node.query.get(draft.parent_id)
                    if not is_own_live_proposal(
                            origin_node, user_id, "github_issue_pending"):
                        result["status"] = "error"
                        result["error"] = "No pending GitHub issue found"
                    elif hold:
                        result.update(hold.hold(
                            name, inp, llm_node, user_id,
                            proposal_draft_id=draft.id))
                    else:
                        user = User.query.get(user_id)
                        username = (
                            user.username if user else str(user_id)
                        )
                        # Optional 1-based positions pick some of the
                        # reply's issues, `all` takes every one not
                        # created yet; with neither, only the last one.
                        result.update(file_issues_for_tool(
                            origin_node, draft, username, client,
                            numbers=inp.get("issue_numbers"),
                            all_unfiled=bool(inp.get("all"))))

            elif name == "update_artifact":
                kind = (inp.get("kind") or "").strip().lower()
                if kind in RESERVED_ARTIFACT_KINDS:
                    result["status"] = "error"
                    result["error"] = RESERVED_ARTIFACT_KINDS[kind]
                elif not _ARTIFACT_KIND_RE.match(kind):
                    result["status"] = "error"
                    result["error"] = (
                        f"Invalid artifact kind: {kind!r}. Use a short "
                        "lowercase slug (letters, digits, dashes)."
                    )
                elif (kind == REFERENCES_DIGEST_KIND
                        and not _digest_open_to_ai(user_id)):
                    # As read_artifact: with "External references" off the
                    # digest is neither read nor written, and the refusal
                    # names no version (no current text follows it).
                    result["status"] = "error"
                    result["error"] = REFERENCES_DIGEST_OFF_ERROR
                else:
                    previous = UserArtifact.latest_for(user_id, kind)
                    if previous is not None and copies is not None:
                        previous = _locked_latest(user_id, kind, previous)
                    latest_number = 0
                    current_id = None
                    new_text = None
                    if (previous is not None
                            and previous.ai_usage not in AI_ALLOWED):
                        write_err = ARTIFACT_KEPT_FROM_AI_ERROR.format(
                            kind=kind)
                    else:
                        if previous is not None:
                            latest_number = version_number(previous)
                        write_err = _base_version_error(
                            inp, kind, latest_number)
                        if write_err is None:
                            write_err = _read_copy_error(
                                copies, previous, kind, latest_number)
                        if write_err is None:
                            new_text, write_err = _resolve_artifact_write(
                                inp, previous)
                        if write_err is None and kind == "intentions":
                            from backend.utils.deleted_intentions import (
                                again_error)
                            write_err = again_error(
                                user_id, previous, new_text)
                        if write_err is not None and previous is not None:
                            # The next round gets the current text to
                            # retry against (_artifact_current_text). Only
                            # its id is kept here.
                            current_id = previous.id
                    if write_err:
                        result["status"] = "error"
                        result["error"] = write_err
                        if current_id is not None:
                            result["current_artifact_id"] = current_id
                            result["current_version"] = latest_number
                    elif hold:
                        # Checked like a write: it names the version it is
                        # based on, which stays the latest until the user
                        # decides (tool_approvals.decide writes it then),
                        # and keeps that version's edit stamp: a tick in
                        # place meanwhile makes approving it save nothing.
                        result.update(hold.hold(
                            name, inp, llm_node, user_id,
                            previous_artifact_id=(previous.id if previous
                                                  else None),
                            kind=kind,
                            stamped=(previous is not None
                                     and copies is not None),
                            base_edited_at=(edit_stamp(previous)
                                            if previous is not None
                                            else None)))
                        result["previous_artifact_id"] = (
                            previous.id if previous else None)
                        result["previous_version"] = latest_number or None
                    else:
                        title = (inp.get("title") or "").strip()
                        if not title:
                            title = (
                                previous.title if previous
                                else UserArtifact.DEFAULT_KINDS.get(
                                    kind, kind.replace("-", " ").title())
                            )
                        # Description: explicit value wins; else carry
                        # forward the previous version's; else the built-in
                        # default for the kind. Mirrors the REST route so AI
                        # writes don't leave a null description (which
                        # blocked editing in the UI).
                        description = (inp.get("description") or "").strip()
                        if not description:
                            description = (
                                previous.description if previous
                                else UserArtifact.DEFAULT_DESCRIPTIONS.get(
                                    kind)
                            )
                        # The row's ai_usage is what the training key
                        # reads wherever the artifact goes next (#326).
                        # The model writes it from THIS conversation, so
                        # it is 'train' only when the owner's default and
                        # the thread's own setting both are: a Chat
                        # thread's content must not come back as a
                        # 'train' row in another thread, and a 'none'
                        # default in a thread the user set to Chat still
                        # gets memory the next turn can read. The chain's
                        # verdict, not the licence — once a 'chat' memory
                        # was in a payload the licence would keep every
                        # later write 'chat' for good. A write from a turn
                        # that took in X API posts, or one that rewrites a
                        # version marked so, carries that mark and is
                        # never 'train' (#689).
                        written_from = _written_from(
                            licence, llm_node, node_chain, previous,
                            user_id=user_id)
                        owner = User.query.get(user_id)
                        writes_train = (
                            owner is not None
                            and owner.default_ai_usage == "train"
                            and written_from is None
                            and determine_api_key_type(node_chain)
                            == "train")
                        artifact = UserArtifact(
                            user_id=user_id,
                            kind=kind,
                            title=title[:128],
                            # Cut like the page's own saves
                            # (routes/artifacts.update_artifact).
                            description=(description[:255]
                                         if description else None),
                            generated_by=(llm_node.llm_model
                                          or "agentic_session"),
                            tokens_used=0,
                            ai_usage="train" if writes_train else "chat",
                            unlicensed_input=written_from,
                        )
                        artifact.set_content(new_text)
                        db.session.add(artifact)
                        db.session.flush()
                        if kind == "intentions":
                            # The person said that one is theirs after all.
                            from backend.utils.deleted_intentions import (
                                endorsed, theirs_again)
                            theirs_again(artifact, endorsed)
                        if copies is not None:
                            # The answer shows the model what it wrote:
                            # a later write in the turn may rest on it.
                            copies.given(artifact)
                        result["status"] = "success"
                        result["artifact_id"] = artifact.id
                        result["kind"] = kind
                        result["created"] = previous is None
                        # Ids only (content stays encrypted-at-rest): the
                        # answer to this write re-resolves both versions,
                        # in this turn's next round and replayed in every
                        # later turn (_artifact_write_report, #604), as
                        # does the Actions-taken diff.
                        result["previous_artifact_id"] = (
                            previous.id if previous else None)
                        # The version numbers, for the Actions-taken row.
                        result["version"] = version_number(artifact)
                        result["previous_version"] = latest_number or None

            elif name in ("read_artifact", "read_todo"):
                # read_todo: the todo's own tool before #218, served for
                # the older threads whose prompts still name it.
                kind = (TODO_KIND if name == "read_todo"
                        else (inp.get("kind") or "").strip().lower())
                if kind == TODO_KIND:
                    # Todo is its own model (not a UserArtifact), pulled on
                    # demand since it's no longer shown inline (#158 Slice
                    # 3), through read_artifact since #218. The kind is kept
                    # on a failure too: the Actions line names the todo list.
                    result["kind"] = kind
                    todo = UserTodo.query.filter_by(
                        user_id=user_id).order_by(
                        UserTodo.created_at.desc()).first()
                    if todo is None or todo.ai_usage not in AI_ALLOWED:
                        result["status"] = "error"
                        result["error"] = (
                            "The todo list is empty or unavailable.")
                    else:
                        # Content re-resolved from the encrypted row at
                        # injection time; only the row id sits in tool meta.
                        result["status"] = "success"
                        result["todo_id"] = todo.id
                elif (kind == REFERENCES_DIGEST_KIND
                        and not _digest_open_to_ai(user_id)):
                    # The saved-references topic map, like semantic_search's
                    # reference matches, only while "External references"
                    # is on; the index leaves it out then as well. The
                    # digest is kept for when the switch is on again.
                    result["kind"] = kind
                    result["status"] = "error"
                    result["error"] = REFERENCES_DIGEST_OFF_ERROR
                elif kind == UserArtifact.HOME_PAGE_KIND:
                    result["kind"] = kind
                    result["status"] = "error"
                    result["error"] = RESERVED_ARTIFACT_KINDS[kind]
                else:
                    # Any other readable kind.
                    artifact = UserArtifact.latest_for(user_id, kind)
                    if (artifact is None
                            or artifact.ai_usage not in AI_ALLOWED):
                        result["status"] = "error"
                        result["error"] = (
                            f"No readable artifact of kind {kind!r}")
                    else:
                        # Content is NOT stored in tool meta (plaintext
                        # column) — the retrieval loop /
                        # _scan_proposal_statuses re-resolves it from the
                        # encrypted row and injects it.
                        result["status"] = "success"
                        result["artifact_id"] = artifact.id
                        result["kind"] = kind

            elif name == "semantic_search":
                # Search the user's own archive by meaning (#155). Embeds the
                # model's query, ranks NodeEmbedding rows (excluding nodes
                # already in this thread), and stores only matched node ids +
                # scores — snippet content is re-resolved at injection time
                # (never in tool_calls_meta), like read_artifact.
                query = (inp.get("query") or "").strip()
                if not query:
                    result["status"] = "error"
                    result["error"] = "semantic_search needs a query."
                elif not account_allows_ai(User.query.get(user_id)):
                    # The query goes to an embedding model: none for an
                    # account set to None (Peter, 2026-11-13). The tool
                    # stays in the list, which depends on config only
                    # (gated_voice_tools: the cache prefix).
                    result["status"] = "error"
                    result["error"] = SEARCH_TOOL_ACCOUNT_NONE_ERROR
                elif kept_from_embeddings(User.query.get(user_id)):
                    # The same for an account that keeps to a provider
                    # other than the embedding model's. The tool stays
                    # in the list here too.
                    result["status"] = "error"
                    result["error"] = SEARCH_TOOL_ONE_PROVIDER_ERROR
                else:
                    from backend.utils.api_keys import get_openai_chat_key
                    from backend.utils.embeddings import (
                        embed_texts,
                        retrieve_relevant_snippets,
                        retrieve_relevant_references,
                    )
                    rag_key = get_openai_chat_key(flask_app.config)
                    if not rag_key:
                        result["status"] = "error"
                        result["error"] = (
                            "Semantic search is unavailable right now.")
                    else:
                        chain_ids = [n.id for n in node_chain]
                        query_vector = embed_texts(
                            [query[:4000]], rag_key, user_id=user_id,
                            request_type="embedding_query",
                        )[0]
                        snippets = retrieve_relevant_snippets(
                            user_id, query[:4000], chain_ids, rag_key,
                            k=flask_app.config.get("RAG_TOP_K", 4),
                            min_score=flask_app.config.get(
                                "RAG_MIN_SCORE", 0.35),
                            query_vector=query_vector,
                        )
                        # Saved external references (tweets/bookmarks/clips)
                        # rank against the same query embedding — one embed
                        # call covers both corpora — but only for users with
                        # the "External references" toggle on (#329); for
                        # everyone else the search is own-archive only.
                        references = []
                        if _external_references_for_user(user_id):
                            references = retrieve_relevant_references(
                                user_id, query_vector,
                                k=flask_app.config.get("RAG_TOP_K", 4),
                                min_score=flask_app.config.get(
                                    "RAG_MIN_SCORE", 0.35),
                            )
                        result["status"] = "success"
                        result["query"] = query
                        result["matches"] = [
                            {"node_id": nid, "score": round(score, 4)}
                            for nid, _created, _snip, score in snippets
                        ]
                        result["ext_matches"] = [
                            {"item_id": r["item_id"],
                             "score": round(r["score"], 4)}
                            for r in references
                        ]

            elif name == "read_full":
                # Query intent, made explicit (#208): resolve a search
                # label (this turn's map) or a numeric archive-entry id.
                # Only the target's identity is stored in meta — content is
                # re-resolved at injection time like every retrieval tool.
                ref = (inp.get("ref") or "").strip()
                target = None
                # A saved reference by the name the recent raw window
                # gives it ("reference 12", quotes.reference_title_lines),
                # only one of the user's own. With the "External
                # references" toggle on, any of them while the account's
                # Default AI usage allows AI; with it off, only the ones
                # this call's window names (in the turn's map, seeded
                # from the window): the user's setting keeps the rest
                # out, and any other id reads as a missing one. A
                # reference opened by name joins the map, so the reply
                # can quote it as {quote:reference N}.
                named_id = reference_id_from_name(ref)
                # Whether this call's window names it (an entry of the
                # user's open to AI quotes it). Only the window's own set
                # counts: a read earlier this turn puts a name in the map
                # but not there.
                in_window = (named_id is not None
                             and named_id in (window_references or ()))
                # Any other name, in an account whose Default AI usage is
                # None, is answered before the reference is looked up:
                # the same answer whatever the id.
                closed_name = (named_id is not None and not in_window
                               and not account_allows_ai(
                                   User.query.get(user_id)))
                if named_id is not None:
                    if not closed_name:
                        key = reference_name(named_id).upper()
                        item = db.session.get(ExternalItem, named_id)
                        if (item is not None and item.user_id == user_id
                                and ((quote_labels and key in quote_labels)
                                     or _external_references_for_user(
                                         user_id))):
                            target = ("external", item.id)
                elif quote_labels and ref.upper() in quote_labels:
                    target = quote_labels[ref.upper()]
                elif ref.isdigit():
                    target = ("node", int(ref))
                if closed_name:
                    result["status"] = "error"
                    result["error"] = READ_REFERENCE_ACCOUNT_NONE_ERROR
                elif target is None:
                    result["status"] = "error"
                    result["error"] = (
                        f"Unknown reference {ref!r} — pass a label from "
                        "this turn's search results, a numeric entry id, "
                        "or a saved reference's name ('reference N').")
                elif (target[0] == "external" and named_id is None
                        and not _external_references_for_user(user_id)):
                    # Defense in depth (#329): a search never hands out an
                    # external label to a user without the toggle, so this
                    # only fires on a stale/forged label.
                    result["status"] = "error"
                    result["error"] = (
                        "Saved external references are not enabled for "
                        "this user.")
                elif (target[0] == "external" and named_id is None
                        and not account_allows_ai(User.query.get(user_id))):
                    # A saved reference has no AI usage of its own: the
                    # account's Default AI usage decides, as it does for
                    # semantic_search, for a label from a search as for
                    # a name (closed_name above).
                    result["status"] = "error"
                    result["error"] = READ_REFERENCE_ACCOUNT_NONE_ERROR
                else:
                    if named_id is not None and quote_labels is not None:
                        quote_labels[key] = target
                    result["status"] = "success"
                    result["kind"], result["ref_id"] = target
                    result["ref"] = ref
                    if in_window:
                        # Opened by a name the window gives: a later
                        # delivery does not ask the account again
                        # (_retrieval_injection_text).
                        result["named_by_window"] = True
                    # Who asked, for the record. Injection re-resolves the
                    # content with permission checks as the user of the
                    # reply that delivers it (_retrieval_injection_text).
                    result["user_id"] = user_id
                    # Display metadata for the Actions-taken chip: the user
                    # never sees search labels, so the chip links to the
                    # actual content instead (external URL / entry node).
                    if target[0] == "external":
                        item = ExternalItem.query.get(target[1])
                        if item is not None:
                            result["url"] = item.url
                            result["author_handle"] = item.author_handle

            elif name == "apply_feedback":
                # Send the feedback the AI proposed under a ### Feedback
                # heading — mirrors apply_github_issue. Gated on a pending
                # draft, so it can't self-confirm in the same turn it
                # proposed (the draft is auto-created after tool execution).
                draft = _find_pending_feedback_draft(node_chain, user_id)
                if not draft:
                    result["status"] = "error"
                    result["error"] = "No pending feedback found"
                else:
                    # Only the user's own live proposal (utils/proposals).
                    origin_node = Node.query.get(draft.parent_id)
                    if not is_own_live_proposal(
                            origin_node, user_id, "feedback_pending"):
                        result["status"] = "error"
                        result["error"] = "No pending feedback found"
                    elif hold:
                        result.update(hold.hold(
                            name, inp, llm_node, user_id,
                            proposal_draft_id=draft.id))
                    else:
                        from backend.utils.feedback import (
                            submit_feedback_from_node,
                        )
                        feedback, err = submit_feedback_from_node(
                            origin_node, user_id
                        )
                        if err:
                            result["status"] = "error"
                            result["error"] = err
                        else:
                            db.session.delete(draft)
                            db.session.flush()
                            update_tool_meta(
                                origin_node,
                                "propose_feedback",
                                {
                                    "apply_status": "completed",
                                    "feedback_id": feedback.id,
                                },
                            )
                            result["status"] = "success"
                            result["feedback_id"] = feedback.id

            elif name == "apply_share":
                # Save the share(s) the AI proposed in :::share blocks
                # as PRIVATE drafts — mirrors apply_feedback. Saving never
                # publishes; publication is a separate action on the Share
                # page. Gated on a pending draft, so it can't self-confirm
                # in the same turn it proposed.
                draft = _find_pending_share_draft(node_chain, user_id)
                if not draft:
                    result["status"] = "error"
                    result["error"] = "No pending share found"
                else:
                    # Only the user's own live proposal (utils/proposals).
                    origin_node = Node.query.get(draft.parent_id)
                    if not is_own_live_proposal(
                            origin_node, user_id, "share_pending"):
                        result["status"] = "error"
                        result["error"] = "No pending share found"
                    elif hold:
                        result.update(hold.hold(
                            name, inp, llm_node, user_id,
                            proposal_draft_id=draft.id))
                    else:
                        from backend.utils.share import (
                            save_share_drafts_from_node,
                        )
                        from backend.utils.tool_meta import (
                            get_tool_meta_entry,
                        )
                        # Blocks already saved via their per-block Save
                        # buttons are skipped — confirm saves the rest.
                        entry = get_tool_meta_entry(
                            origin_node, "propose_share") or {}
                        already = set(entry.get("saved_indexes") or [])
                        saved, total, err = save_share_drafts_from_node(
                            origin_node, user_id, skip=already
                        )
                        if err:
                            result["status"] = "error"
                            result["error"] = err
                        else:
                            db.session.delete(draft)
                            db.session.flush()
                            new_ids = [s.id for _, s in saved]
                            share_ids = (
                                entry.get("share_ids") or []) + new_ids
                            saved_indexes = sorted(
                                already | {i for i, _ in saved})
                            update_tool_meta(
                                origin_node,
                                "propose_share",
                                {
                                    "apply_status": "completed",
                                    "share_id": share_ids[0],
                                    "share_ids": share_ids,
                                    "saved_indexes": saved_indexes,
                                },
                            )
                            result["status"] = "success"
                            result["share_id"] = share_ids[0]
                            result["share_ids"] = share_ids

            elif name == "apply_errand":
                # A spoken yes to an errand: the note is written, nothing
                # is sent. Not held for approval: it writes into no
                # document of the user's, and they read it before it goes.
                from backend.utils import errands
                errand_id = errands.write_after_yes(
                    user_id, node_chain, llm_node)
                if errand_id is None:
                    result["status"] = "error"
                    result["error"] = "No errand is waiting for a yes"
                else:
                    result["status"] = "success"
                    result["errand_id"] = errand_id

            elif name in ("propose_todo", "propose_github_issue"):
                # These are no longer tools — proposals are auto-detected
                # from headings. Ignore gracefully if LLM still calls them.
                result["status"] = "ignored"
            else:
                result["status"] = "error"
                result["error"] = f"Unknown tool: {name}"

        except Exception as e:
            from backend.utils.error_privacy import (
                TOOL_FAILED_TEXT, describe_exception, user_written_text,
            )
            logger.error("Tool execution error for %s: %s", name,
                         describe_exception(e), exc_info=True)
            result["status"] = "error"
            # Stored in tool_calls_meta (shown under "Actions taken") and
            # sent back to the model: the same fixed text for both.
            result["error"] = user_written_text(e) or TOOL_FAILED_TEXT

        tool_results.append(result)

    return tool_results


def build_user_export_content(user, max_tokens=None, *, filter_ai_usage,
                              **kwargs):
    """Import the actual implementation from export_data routes.

    Pass-through **kwargs (like the sibling wrapper in tasks/exports.py)
    so new params of the real implementation don't need to be mirrored
    here — an explicit param list once silently dropped `created_after`.
    """
    from backend.routes.export_data import build_user_export_content as _build
    return _build(user, max_tokens, filter_ai_usage=filter_ai_usage, **kwargs)


def get_user_profile_content(user_id, pinned_node=None, usage=None):
    """
    Resolve the user profile for an LLM prompt.

    Returns the UserProfile object if ai_usage is 'chat' or 'train',
    otherwise None. If *pinned_node* carries a recorded version
    (NodeContextArtifact, written by ``attach_context_artifacts`` at session
    start — see #191), that exact version is used: the same one the data
    export references, so the session sees one coherent point-in-time
    snapshot instead of re-fetching "latest now" each turn. Falls back to
    the latest when the node has no binding (e.g. legacy nodes). ai_usage is
    re-checked on the resolved row so a mid-session opt-out is honored.
    The row reports to *usage* (#326).
    """
    profile = _own_pin(
        pinned_node.get_artifact("profile") if pinned_node else None,
        user_id)
    if profile is None:
        # A large build's windows and groups are never the profile: the
        # previous one stays until the build's final merge (#545).
        from backend.utils.profile_versions import current_profile_query
        profile = current_profile_query(user_id).first()

    if profile and profile.ai_usage in AI_ALLOWED:
        if usage is not None:
            usage.note_row(USER_PROFILE_PLACEHOLDER, profile, "the profile")
        return profile
    return None


def get_user_todo_content(user_id, pinned_node=None, usage=None):
    """
    Resolve the user todo content for an LLM prompt.

    Returns the todo content if ai_usage permits AI access, otherwise None.
    Prefers the version recorded on *pinned_node* (see #191), falling back to
    the latest when the node has no binding. ai_usage is re-checked on the
    resolved row so a mid-session opt-out is honored. The row reports to
    *usage* (#326).
    """
    todo = _own_pin(
        pinned_node.get_artifact("todo") if pinned_node else None, user_id)
    if todo is None:
        todo = UserTodo.query.filter_by(user_id=user_id).order_by(
            UserTodo.created_at.desc()
        ).first()

    if todo and todo.ai_usage in AI_ALLOWED:
        if usage is not None:
            usage.note_row(USER_TODO_PLACEHOLDER, todo, "the todo list")
        return todo.get_content()
    return None


def get_user_recent_content(user_id, pinned_node=None, usage=None):
    """Resolve the recent context summary for an LLM prompt.

    Prefers the version recorded on *pinned_node* (see #191) — the same one
    the data export references — so the session sees a coherent snapshot.
    Falls back (legacy nodes) to the latest summary for the *current*
    profile, so summaries from before a profile update are not returned.
    ai_usage is re-checked on the resolved row so a mid-session opt-out is
    honored. The row reports to *usage* (#326).
    """
    rc = _own_pin(
        pinned_node.get_artifact("recent_context") if pinned_node else None,
        user_id)
    if rc is None:
        from backend.utils.profile_versions import current_profile_query
        profile = current_profile_query(user_id).filter(
            UserProfile.ai_usage.in_(AI_ALLOWED)
        ).first()
        profile_id = profile.id if profile else None

        q = UserRecentContext.query.filter_by(user_id=user_id)
        if profile_id is not None:
            q = q.filter_by(profile_id=profile_id)
        else:
            q = q.filter(UserRecentContext.profile_id.is_(None))
        rc = q.order_by(UserRecentContext.created_at.desc()).first()

    if rc and rc.ai_usage in AI_ALLOWED:
        if usage is not None:
            usage.note_row(USER_RECENT_PLACEHOLDER, rc,
                           "the recent context summary")
        return rc
    return None


def _recent_raw_reference_lines(tools):
    """How the recent raw window of a call shows each saved reference
    the user's entries quote (Peter, voice review 2026-11-12: recent
    entries show a saved reference by title). A call with *tools* (any
    voice / textmode chain, and its pre-warm) gets a line naming the
    reference instead of its text: REFERENCE_LINE_NAMED, which adds the
    name read_full opens it by, while read_full is in the tool list;
    REFERENCE_LINE under the SEMANTIC_SEARCH_AGENTIC killswitch, which
    drops read_full. A call without tools (Reflect, Orient, a
    placeholder typed into a message with no agentic prompt) keeps the
    text: None. Depends on *tools* and config only, so the pre-warm
    render and the generation loop agree byte for byte (#187); the
    render cache key carries both (#192, _system_render_variant)."""
    if not tools:
        return None
    if any(t.get("name") == "read_full"
           for t in gated_voice_tools(flask_app.config)):
        return REFERENCE_LINE_NAMED
    return REFERENCE_LINE


def get_user_recent_raw_content(user_id, created_before=None, usage=None,
                                reference_titles=None):
    """Get the most recent ~10K tokens of raw user writing.

    Always returns a fixed window of the last ~10K tokens regardless of
    when the recent context summary was last generated.  This guarantees
    a consistent window of high-fidelity recent context.

    Artifacts are collapsed to their reference lines (#518): a thread
    started from a system prompt shows "[System Prompt: …]" and
    "[User Profile vN (ref #…)]" instead of the full prompt and profile,
    which the agentic prompt already carries. The 10K budget then counts
    only the entries.

    Args:
        created_before: Upper bound timestamp. Nodes created at/after this
            time are excluded to avoid duplicating current session context.
        usage: A ContextUsage; every entry, quote and reference the window
            renders reports to it (#326).
        reference_titles: REFERENCE_LINE or REFERENCE_LINE_NAMED names
            each saved reference the user's entries quote by a line
            (title or author, source; NAMED adds the name read_full
            opens it by) instead of giving its text; see
            _recent_raw_reference_lines. A window that quotes none is
            the same bytes either way. The ids of the references named
            by the name read_full opens them by go into
            *usage*.named_references.

    The markers left as written in other people's text come back held
    (quotes.hold_quotes); the caller releases them (quotes.release_quotes)
    after any quote pass it runs over the filled text.

    Returns:
        dict with keys (content, earliest, latest) or None if no data.
    """
    from backend.routes.export_data import (
        build_user_export_content as _build_export,
    )
    user = User.query.get(user_id)
    if not user:
        return None

    lines = (ReferenceLines(named=reference_titles == REFERENCE_LINE_NAMED)
             if reference_titles else None)
    result = _build_export(
        user,
        max_tokens=10000,
        filter_ai_usage=True,
        created_before=created_before,
        chronological_order=False,
        return_metadata=True,
        collapse_artifacts=True,
        licence=(usage.licence(USER_RECENT_RAW_PLACEHOLDER)
                 if usage is not None else None),
        hold_others_markers=True,
        reference_titles=lines,
    )
    if not result:
        return None
    if lines is not None and usage is not None:
        usage.named_references.update(lines.ids)

    return {
        "content": result["content"],
        "earliest": result.get("earliest_node_created_at"),
        "latest": result.get("latest_node_created_at"),
        "token_count": result.get("token_count", 0),
    }


# {ca_tweets} (PoC, 2026-09-13): the prompt carries a day of the Community
# Archive corpus (~250k tokens). A glean is a live call (#435); only the
# admin's experiments that ask for it (READ_BATCH_MARKER) go through the
# provider's Batch API. The task polls its own batch by re-queueing
# itself (Celery retry with a countdown). A poll is one provider call made
# before anything else is loaded: the chain and the {ca_tweets} render
# (~66k tokens, a duckdb scan) are built only by the run that finds the
# batch ended, the collecting run. 120 s × 800 polls covers the Batch
# API's 24 h window; the countdown stays well under the Redis visibility
# timeout so an ETA task is never redelivered.
#
# The batch lives on the node's tool_calls_meta as the "_batch" entry
# (underscore names are hidden by the UI, like "_mode"):
#   {name: "_batch", batch_id, custom_id, model, provider, key_type,
#    submitted_at,
#    status: "submitted" | "cancelling" | "ended" | "cancelled",
#    last_polled_at (the poll heartbeat), ended_at (the provider's end,
#    as first seen by a poll), collected_at (the reply finalized: set
#    with status "ended" in the completion commit), resumed_at /
#    resumed_count (the backstop), cancel_requested_at / cancel_reason /
#    cancel_error / cancel_outcome (a withdrawal, see _ca_batch_poll)}
# "submitted" and "cancelling" mean a collect is still owed for the
# batch: the poll, the backstop (resume_stuck_feed_batches), the admin's
# cancel-and-rerun (routes/read.py) and the thread page all look for
# those two. "cancelling" is a batch the poll asked the provider to
# withdraw (the user hit the spend cap while it was queued); what the
# provider then reports decides between collecting it (it ran before
# the cancel took effect and was billed) and "cancelled" (it never ran
# and is not billed).
CA_BATCH_POLL_SECONDS = 120
CA_BATCH_MAX_POLLS = 800
CA_TWEETS_STUB = "(see Community Archive tweets above)"
# ca_refs of a collecting run whose picks resolve against the reply's
# pinned render (FeedRender) instead of a fresh render of the day; see
# _collect_feed_reply.
CA_REFS_PINNED = "pinned"


def _read_requested(node):
    """True when the Read button created this placeholder inside a read
    thread (READ_FURTHER_MARKER in its tool_calls_meta, routes/read.py)."""
    meta, _ = _batch_meta(node)
    return any(isinstance(m, dict) and m.get("name") == READ_FURTHER_MARKER
               for m in meta)


def _read_batch_requested(node):
    """True only when an admin asked for this read through the Batch API
    (READ_BATCH_MARKER: /read/start, a batch rerun). Every other read is
    a live call (#435: a glean is always live, the user waits for it),
    whatever else its node carries: the batch is the exception that has
    to be asked for, so no glean can end up in one."""
    from backend.utils.glean import READ_BATCH_MARKER
    meta, _ = _batch_meta(node)
    return any(isinstance(m, dict) and m.get("name") == READ_BATCH_MARKER
               for m in meta)


def _superseded(llm_node, this_task_id):
    """Whether another run now owns *llm_node* (the admin's rerun gave it
    a new task id): read from the database, not the session's copy."""
    if not this_task_id:
        return False
    owner = db.session.query(Node.llm_task_id).filter(
        Node.id == llm_node.id).scalar()
    return bool(owner) and owner != this_task_id


CA_BATCH_PROVIDERS = ("anthropic", "openai")
CA_BATCH_LIVE_STATUSES = ("submitted", "cancelling")
# A Read whose owner's "Delete all my content" came after it was asked
# for (#590), or whose account is being deleted: it did not run, or its
# result was dropped. Shown on the node after a restore, as the reason of
# a failed gleaning: users know the read as Glean (#435).
READ_ON_HOLD_TEXT = ("Glean did not run: your content was deleted. You "
                     "can restore it on the Account page.")
# What a read withdrawn at the provider says in place of its reply, the
# same for everyone who can see it.
CA_BATCH_CANCELLED_TEXT = "This read was cancelled."
# The reply's error when the poll cap ended the wait; the owner's alone.
CA_BATCH_GAVE_UP_TEXT = (
    "Loore stopped waiting for the model's answer. The problem has been "
    "reported. Please try again.")
# Why it was withdrawn: the reply's error, which goes to its owner only
# (llm-status, the llm-stream done event). A spend-limit message is the
# owner's alone.
CA_BATCH_WITHDRAWN_TEXT = (
    "This read was cancelled before it ran: the monthly spend cap was "
    "reached while it was queued at the provider, so the request was "
    "withdrawn and nothing was billed.")


def _batch_meta(node):
    """(tool_calls_meta as a list, the live "_batch" entry or None): the
    submitted one, or the one being withdrawn (cancelling). A cancelled
    entry (the admin's cancel-and-rerun, or a withdrawal that never ran)
    stays in the meta as history, an ended one belongs to a completed
    reply."""
    meta = []
    if node.tool_calls_meta:
        try:
            meta = json.loads(node.tool_calls_meta) or []
        except (json.JSONDecodeError, TypeError):
            meta = []
    entry = next((m for m in meta if isinstance(m, dict)
                  and m.get("name") == "_batch"
                  and m.get("status") in CA_BATCH_LIVE_STATUSES), None)
    return meta, entry


def _task_retries(task):
    return getattr(getattr(task, "request", None), "retries", None)


def _request_batch_cancel(entry, api_key, provider):
    """Ask the provider to cancel the batch in *entry*. Best effort: a
    refusal (already ended, gone, network) is recorded on the entry and
    changes nothing, since the outcome is read from the batch's results
    either way."""
    from backend.utils import llm_batch
    cancel_one = {
        "anthropic": llm_batch.anthropic_batch_cancel_one,
        "openai": llm_batch.openai_batch_cancel_one,
    }[provider]
    try:
        return cancel_one(api_key, entry["batch_id"])
    except Exception as e:  # noqa: BLE001 - recorded, not fatal
        from backend.utils.error_privacy import describe_exception
        logger.warning("Batch %s cancel request failed: %s",
                       entry.get("batch_id"), describe_exception(e))
        entry["cancel_error"] = type(e).__name__
        return None


def _delete_batch_files(entry):
    """Delete what the provider keeps of the ended one-item batch in
    *entry* once its outcome is saved on the node: an OpenAI batch's
    input, output and error files (#667), an Anthropic batch itself
    (#693; a failed delete is tried again by the hourly sweep). Best
    effort, never raises. The task's soft time limit is let through."""
    if not entry:
        return
    from backend.utils import llm_batch, soft_limit
    if (entry.get("provider") or "anthropic") == "anthropic":
        from backend.utils import anthropic_batch_deletion
        anthropic_batch_deletion.delete_now(
            [entry.get("batch_id")], anthropic_batch_deletion.READ_SOURCE,
            key_type=entry.get("key_type") or "chat")
        return
    if entry.get("provider") != "openai":
        return
    try:
        keys = llm_batch.apply_batch_key_override(
            get_api_keys_for_usage(flask_app.config,
                                   entry.get("key_type") or "chat"),
            flask_app.config)
        llm_batch.delete_openai_batch_files_by_id(
            keys.get("openai"), entry.get("batch_id"))
    except Exception as e:  # noqa: BLE001 - never fails the reply
        soft_limit.reraise(e)
        logger.warning("Deleting the files of batch %s failed (%s)",
                       entry.get("batch_id"), type(e).__name__)


def _withdraw_batch_reply(llm_node, meta, entry):
    """The provider confirmed the withdrawn batch never ran: nothing was
    billed, so no cost row; the node ends 'cancelled', its text says the
    read was cancelled and its error, for the owner only, says why."""
    now = datetime.utcnow().isoformat(timespec="seconds")
    entry["status"] = "cancelled"
    entry["cancelled_at"] = now
    entry["cancel_outcome"] = "not_processed"
    entry["last_polled_at"] = now
    llm_node.tool_calls_meta = json.dumps(meta)
    llm_node.set_content(CA_BATCH_CANCELLED_TEXT)
    llm_node.token_count = approximate_token_count(CA_BATCH_CANCELLED_TEXT)
    llm_node.llm_task_status = "cancelled"
    llm_node.llm_task_progress = 100
    llm_node.llm_task_error = CA_BATCH_WITHDRAWN_TEXT
    db.session.commit()
    logger.warning("Node %s: batch %s withdrawn before it ran (%s); "
                   "not billed", llm_node.id, entry.get("batch_id"),
                   entry.get("cancel_reason"))


def _ca_batch_poll(task, llm_node, parent_node, meta, entry, user_id):
    """Ask the provider about the live batch in *entry*: one call, nothing
    else loaded. Returns ("ended", resp) once the batch has ended with
    the item processed (resp: the sync provider call's shape plus
    batch=True for the cost log); while it is still processing, stamps
    the poll heartbeat and re-queues the task.

    A user who hit the monthly spend cap while their batch was queued
    gets it withdrawn: the poll asks the provider to cancel and the entry
    becomes "cancelling". What the provider reports afterwards decides:
    an item that ran before the cancel took effect is billed by the
    provider, so it is collected and its cost logged like any other;
    one that never ran is not billed, and the poll returns
    ("withdrawn", None) with the node marked cancelled (see
    _withdraw_batch_reply). The provider's terminal verdict on the item
    raises BatchItemFailed (a cancel nobody here asked for included);
    anything else that fails here is re-queued by the task's error
    handler with the entry still live. A batch already deleted because
    another run saved its outcome returns ("settled", None), and the
    node is left as that run left it."""
    from backend.utils import llm_batch
    from backend.utils.spend import user_is_capped
    provider = entry.get("provider") or "anthropic"
    collect_one = {
        "anthropic": llm_batch.anthropic_batch_collect_one,
        "openai": llm_batch.openai_batch_collect_one,
    }[provider]
    # The key the batch was submitted under. An entry from before the
    # key type was stored falls back to the chain (a load, not a render).
    key_type = entry.get("key_type")
    if not key_type:
        chain = _load_node_chain(
            parent_node, user_id,
            in_shared_thread=llm_node.audience_root_id is not None)
        key_type = determine_api_key_type(chain, logger=logger)
        if _carries_circle_text(chain, llm_node):
            key_type = 'chat'
        entry["key_type"] = key_type  # once; written with the heartbeat
    api_keys = llm_batch.apply_batch_key_override(
        get_api_keys_for_usage(flask_app.config, key_type),
        flask_app.config)
    withdrawing = entry.get("status") == "cancelling"
    try:
        status, resp = collect_one(
            api_keys[provider], entry["batch_id"], entry["custom_id"])
    except BatchItemCancelled:
        if not withdrawing:
            raise
        _withdraw_batch_reply(llm_node, meta, entry)
        return "withdrawn", None
    except BatchItemGone:
        # The batch (Anthropic) or its files (OpenAI) are deleted once an
        # outcome is saved (#667, #693). A run that overlapped the one
        # that saved it leaves the node as that run left it; otherwise
        # the batch was deleted from outside Loore, a verdict.
        db.session.refresh(llm_node)
        if llm_node.llm_task_status not in ("pending", "processing"):
            logger.info("Node %s: batch %s already settled by another "
                        "run", llm_node.id, entry.get("batch_id"))
            return "settled", None
        raise
    except BatchItemPolicyBlocked as e:
        # The provider's verdict like any BatchItemFailed: the node fails
        # and nothing submits the turn again on its own. Reported with
        # tags only (Peter, 2026-11-04).
        from backend.utils.refusal_backoff import report_policy_block
        report_policy_block(user_id, e.code, entry.get("model"),
                            "read batch")
        raise
    except Exception as e:
        # A poll refused for an account reason (a revoked key, say) is
        # reported (#369) and, like any other failed poll, asked again by
        # the task's error handler: the batch is already submitted and
        # billed, and the next poll after the fix collects it.
        _raise_for_account_failure(e, provider, model_call=False,
                                   api_key=api_keys[provider])
        raise
    # Heartbeat for resume_stuck_feed_batches: a poll that stops
    # arriving means the scheduled retry died with its worker.
    now = datetime.utcnow().isoformat(timespec="seconds")
    entry["last_polled_at"] = now
    if resp is None:
        if not withdrawing and user_is_capped(user_id):
            # Withdraw: unprocessed requests are not billed. A request
            # already in flight completes and is billed; the next polls
            # read which of the two it was from the batch's results.
            _request_batch_cancel(entry, api_keys[provider], provider)
            entry["status"] = "cancelling"
            entry["cancel_requested_at"] = now
            entry["cancel_reason"] = "spend_cap"
            logger.warning(
                "Node %s: user %s hit the spend cap; batch %s cancel "
                "requested (poll %s)", llm_node.id, user_id,
                entry["batch_id"], _task_retries(task))
        llm_node.tool_calls_meta = json.dumps(meta)
        db.session.commit()
        logger.info("Node %s: batch %s still %s (poll %s)", llm_node.id,
                    entry["batch_id"], status, _task_retries(task))
        raise task.retry(countdown=CA_BATCH_POLL_SECONDS,
                         max_retries=CA_BATCH_MAX_POLLS)
    if withdrawing:
        # Ran before the cancel took effect: billed by the provider, so
        # collected and logged like any other reply.
        entry["cancel_outcome"] = "processed"
    # The entry stays live until the reply is finalized (see
    # _close_batch_entry): if this collecting run dies, the next poll
    # fetches the same result again instead of submitting a second batch.
    entry.setdefault("ended_at", now)
    llm_node.tool_calls_meta = json.dumps(meta)
    db.session.commit()
    logger.info("Node %s: batch %s ended (poll %s); collecting",
                llm_node.id, entry["batch_id"], _task_retries(task))
    return "ended", resp


def _ca_batch_submit(task, llm_node, model_id, api_model, messages,
                     api_key, key_type, model_config, ca_refs=None,
                     provider="anthropic", user_id=None):
    """Submit the turn as a one-item batch, record the "_batch" entry on
    the node and re-queue the task for its first poll. Never returns.
    ``user_id``: the user the turn is for (an OpenAI request carries its
    safety identifier)."""
    from backend.utils import llm_batch
    submit_one = {
        "anthropic": llm_batch.anthropic_batch_submit_one,
        "openai": llm_batch.openai_batch_submit_one,
    }[provider]
    max_tokens = min(
        model_config.get("max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS),
        DEFAULT_MAX_OUTPUT_TOKENS)
    custom_id = f"node-{llm_node.id}"
    from backend.utils.ca_feed import FEED_SCHEMA
    extra = {"user_id": user_id} if provider == "openai" else {}
    try:
        batch_id = submit_one(
            api_key, custom_id, api_model, messages, max_tokens,
            output_schema=FEED_SCHEMA if ca_refs is not None else None,
            **extra)
    except Exception as e:
        # A spend limit, billing or the key refuses the submit like a
        # live call: the user gets the readable error, the admin an
        # alert (#369).
        _raise_for_account_failure(e, provider, api_model, api_key=api_key)
        raise
    meta, _ = _batch_meta(llm_node)
    meta.append({
        "name": "_batch", "batch_id": batch_id, "custom_id": custom_id,
        "model": model_id, "provider": provider, "key_type": key_type,
        "submitted_at": datetime.utcnow().isoformat(timespec="seconds"),
        "status": "submitted",
    })
    llm_node.tool_calls_meta = json.dumps(meta)
    llm_node.llm_task_progress = 50
    # Deleted at Anthropic once the reply is no longer at work (#693).
    from backend.utils import anthropic_batch_deletion
    anthropic_batch_deletion.register(
        provider, batch_id, anthropic_batch_deletion.READ_SOURCE,
        key_type=key_type, node_id=llm_node.id)
    db.session.commit()
    logger.info("Node %s: batch %s submitted; polling every %ss",
                llm_node.id, batch_id, CA_BATCH_POLL_SECONDS)
    raise task.retry(countdown=CA_BATCH_POLL_SECONDS,
                     max_retries=CA_BATCH_MAX_POLLS)


def _batch_history(node):
    """The node's "_batch" entries, any status, to carry across a
    rewrite of its tool meta."""
    meta, _ = _batch_meta(node)
    return [m for m in meta if isinstance(m, dict)
            and m.get("name") == "_batch"]


def _close_batch_entry(node, batch_id):
    """Mark the live "_batch" entry for *batch_id* ended. Called by the
    finalize so the flip lands in the same commit as the completion:
    a collecting run that dies earlier leaves the entry submitted, and
    the next poll collects the same result instead of paying for a
    second batch."""
    meta, entry = _batch_meta(node)
    if entry is None or (batch_id and entry.get("batch_id") != batch_id):
        return
    entry["status"] = "ended"
    entry["collected_at"] = datetime.utcnow().isoformat(timespec="seconds")
    node.tool_calls_meta = json.dumps(meta)


def _other_batch(entry, resp):
    """Whether the live "_batch" entry belongs to another batch than the
    result *resp* came from (as _close_batch_entry checks)."""
    batch_id = resp.get("batch_id")
    return bool(batch_id) and entry.get("batch_id") != batch_id


def _claim_failed_feed_cost(node, resp):
    """Whether this run logs the cost of a feed reply whose collect
    failed: one the collect could not use (FeedReplyError), one dropped
    because the owner's writing is on hold, or one whose picks could not
    be saved (a database error). A live call is billed per call, so its
    run always does. A batch result is billed once but can be collected
    more than once: the entry stays submitted on the failed node, so a
    duplicate poll or a re-dispatched run fetches the same result and
    fails the same way, and after a failed save the error handler polls
    the batch again on purpose. The first collect stamps the live entry
    (failed_cost_logged_at), which lands in the same commit as its cost
    row; a later collect of that batch finds the stamp and logs nothing,
    and neither does the finalize of a later collect that succeeds
    (_feed_cost_already_logged)."""
    if not resp.get("batch"):
        return True
    meta, entry = _batch_meta(node)
    if entry is None or _other_batch(entry, resp):
        # No live entry, or the live entry is a newer batch's (the node
        # was rerun while this result was being collected): this result
        # is logged, and the newer batch's entry is left unstamped so
        # its own cost is still logged.
        return True
    if entry.get("failed_cost_logged_at"):
        logger.info("Node %s: cost of batch %s already logged; not "
                    "logging it again", node.id, entry.get("batch_id"))
        return False
    entry["failed_cost_logged_at"] = datetime.utcnow().isoformat(
        timespec="seconds")
    node.tool_calls_meta = json.dumps(meta)
    return True


def _feed_cost_already_logged(node, resp):
    """Whether the finalize skips the cost row of the batch result *resp*
    because an earlier collect of the same batch already wrote it: that
    collect failed to save the picks, logged the billed call
    (_claim_failed_feed_cost) and was polled again, and this collect
    succeeded. A live call is never logged before its finalize."""
    if not resp.get("batch"):
        return False
    _, entry = _batch_meta(node)
    if (entry is None or _other_batch(entry, resp)
            or not entry.get("failed_cost_logged_at")):
        return False
    logger.info("Node %s: cost of batch %s logged by an earlier collect; "
                "not logging it again", node.id, entry.get("batch_id"))
    return True


def _collect_feed_reply(llm_node, resp, ca_refs):
    """Turn the feed's JSON answer into the reply: each pick becomes a
    saved reference + FeedPick row (rank, relevance, recommend and the
    quote-tweet text, for judging the model's claims against the user's
    verdicts later), and the node text is the whole rendered feed: the
    verdict, then each quote-tweet over its {quote_ext:ID} marker. The
    same path serves the batch collect and the admin's live rerun."""
    from backend.utils.ca_feed import (
        parse_feed_reply, render_feed_reply, save_feed_picks)
    # A refusal is the provider's verdict on this request (#454): the text
    # is an apology, not JSON. Say so, naming the model, before parsing.
    # Terminal like a parse failure (the stored batch result is immutable);
    # the same request would likely be refused again, and a user's provider
    # is never switched.
    if resp.get("refused"):
        model_name = llm_node.llm_model or "unknown model"
        err = FeedReplyError(f"the model refused the Glean ({model_name})")
        err.user_text = (
            f"The model ({model_name}) refused this Glean. Choose another "
            "model.")
        raise err
    # A reply cut off at the output limit is not the promised object even
    # where its prefix happens to parse. Like a parse failure it is a
    # verdict on this reply (FeedReplyError), not a condition a later
    # collect could change: the stored batch result is immutable.
    if resp.get("truncated"):
        raise FeedReplyError(
            "feed reply was cut off at the output limit (max_tokens)")
    if ca_refs is CA_REFS_PINNED:
        # Resolve the cited numbers against the render this reply was
        # made from, fetching only the picked tweets by id.
        from backend.tasks.imports import snapshot_dir_for
        ca_refs = refs_from_render(
            llm_node.feed_render, resp["content"],
            snapshot_dir_for(flask_app.config))
    else:
        # The admin's live rerun: the render is this run's own, so ca_refs
        # is the whole of it. Picks whose number is outside it are dropped
        # by parse_feed_reply below; count them as the batch collect does
        # (refs_from_render), so a Read of only such picks is not
        # reported as one where the model picked nothing. (A batch from
        # before renders were pinned has no row: nothing to count on.)
        from backend.models import FeedRender
        render = FeedRender.query.filter_by(node_id=llm_node.id).first()
        if render is not None:
            render.dropped_picks = count_dropped_picks(
                resp["content"], ca_refs)
    verdict, picks = parse_feed_reply(resp["content"], ca_refs)
    rows = save_feed_picks(llm_node.human_owner_id, llm_node, picks)
    # The picks are the tweets the reply shows. A "#12" in the verdict or
    # a quote-tweet stays text: the number belongs to this run's list,
    # and linking it showed the user a tweet the model never meant (a
    # verdict's "the list runs only to #5619", 2026-10-13).
    resp["content"] = render_feed_reply(
        verdict, [(r.get_why(), r.external_item_id) for r in rows])
    logger.info("Node %s: feed reply with %d picks (%d recommended)",
                llm_node.id, len(rows),
                sum(1 for r in rows if r.recommended))
    return resp


# A submitted batch whose last heartbeat is older than this is presumed
# orphaned: the poll runs every CA_BATCH_POLL_SECONDS, so three misses
# means the retry chain is gone (a hard worker kill loses scheduled
# retries; a warm shutdown re-queues them).
CA_BATCH_STALE_SECONDS = 3 * CA_BATCH_POLL_SECONDS + 60


def find_stuck_feed_batches(now=None):
    """Nodes still 'processing' on a live batch (submitted, or being
    withdrawn) with no poll heartbeat for CA_BATCH_STALE_SECONDS.
    Returns [(node, batch_entry)]."""
    now = now or datetime.utcnow()
    stale = []
    rows = (Node.query
            .filter(Node.node_type == "llm",
                    Node.llm_task_status == "processing",
                    Node.deleted_at.is_(None),
                    Node.tool_calls_meta.isnot(None),
                    Node.tool_calls_meta.like('%"_batch"%'))
            .all())
    for node in rows:
        _, entry = _batch_meta(node)
        if entry is None:
            continue
        last = entry.get("last_polled_at") or entry.get("submitted_at")
        try:
            last_dt = datetime.fromisoformat(last) if last else None
        except ValueError:
            last_dt = None
        if last_dt is None or (now - last_dt).total_seconds() > CA_BATCH_STALE_SECONDS:
            stale.append((node, entry))
    return stale


@celery.task(name="backend.tasks.llm_completion.resume_stuck_feed_batches")
def resume_stuck_feed_batches():
    """Beat backstop for the batch poll (every 10 min): re-dispatch
    generate_llm_response for any submitted feed batch whose poll
    heartbeat stopped. The re-run finds the stored batch id and polls
    or collects it; a batch that has ended is collected exactly once
    (save_feed_picks is idempotent and a collected node is no longer
    'processing', so the next sweep skips it). The dispatch stamps the
    heartbeat so one orphan is resumed once per stale window."""
    with flask_app.app_context():
        resumed = []
        for node, entry in find_stuck_feed_batches():
            parent = Node.query.get(node.parent_id) if node.parent_id else None
            if parent is None:
                continue
            source_mode = None
            try:
                mode = next((m for m in json.loads(node.tool_calls_meta)
                             if isinstance(m, dict) and m.get("name") == "_mode"), None)
                source_mode = mode.get("source_mode") if mode else None
            except (json.JSONDecodeError, TypeError):
                pass
            # Task id chosen here and committed before the dispatch: the
            # task bails when the node's task id is not its own (see the
            # superseded-poll guard in generate_llm_response).
            task_id = str(uuid.uuid4())
            meta = json.loads(node.tool_calls_meta)
            for m in meta:
                if isinstance(m, dict) and m.get("name") == "_batch":
                    m["last_polled_at"] = datetime.utcnow().isoformat(timespec="seconds")
                    m["resumed_at"] = m["last_polled_at"]
                    m["resumed_count"] = int(m.get("resumed_count") or 0) + 1
            node.tool_calls_meta = json.dumps(meta)
            node.llm_task_id = task_id
            db.session.commit()
            generate_llm_response.apply_async(
                args=(parent.id, node.id, node.llm_model,
                      node.human_owner_id),
                kwargs={"source_mode": source_mode},
                task_id=task_id,
            )
            resumed.append(node.id)
            logger.warning("Resumed orphaned feed batch %s on node %s (task %s)",
                           entry.get("batch_id"), node.id, task_id)
        return {"resumed": resumed}


class LLMCompletionTask(Task):
    """Custom task class with error handling."""

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        """Called when task fails."""
        # In the new scheme, the llm_node_id is the second argument
        llm_node_id = args[1] if len(args) > 1 else None
        if llm_node_id:
            with flask_app.app_context():
                node = Node.query.get(llm_node_id)
                # Skip nodes already finalized: when a CONTINUATION call
                # fails mid-loop, args[1] is the turn's FIRST node — a
                # completed interim step whose status must survive (the
                # in-flight continuation node is failed by the task body).
                if node and node.llm_task_status not in (
                        'completed', 'cancelled'):
                    node.llm_task_status = 'failed'
                    # Store error message if not already set
                    if not node.llm_task_error:
                        node.llm_task_error = reply_error_text(exc)
                    db.session.commit()
                    from backend.utils.error_privacy import describe_exception
                    logger.error(
                        "LLM completion failed for node %s: %s",
                        llm_node_id, describe_exception(exc))


def _own_system_values(text, system_node, user_id, usage):
    """The value of each personal placeholder in *text* (the user's own
    system node), from the versions pinned on the node; see
    render_system_message. Only the placeholders the text carries are
    resolved, so only their rows report to *usage*."""
    values = {}
    if USER_PROFILE_PLACEHOLDER in text:
        profile_obj = get_user_profile_content(
            user_id, pinned_node=system_node, usage=usage)
        values[USER_PROFILE_PLACEHOLDER] = (
            profile_obj.get_content() if profile_obj else "")
    if USER_TODO_PLACEHOLDER in text:
        values[USER_TODO_PLACEHOLDER] = get_user_todo_content(
            user_id, pinned_node=system_node, usage=usage) or ""
    if USER_RECENT_PLACEHOLDER in text:
        rc = get_user_recent_content(
            user_id, pinned_node=system_node, usage=usage)
        values[USER_RECENT_PLACEHOLDER] = rc.get_content() if rc else ""
    if USER_RECENT_RAW_PLACEHOLDER in text:
        raw_result = get_user_recent_raw_content(
            user_id, created_before=system_node.created_at, usage=usage,
            reference_titles=_recent_raw_reference_lines(
                chain_has_agentic_prompt([system_node])))
        raw_text = ""
        if raw_result:
            raw_text = format_date_metadata(
                covers_start=raw_result.get("earliest"),
                covers_end=raw_result.get("latest"),
                tokens=raw_result.get("token_count"),
            ) + raw_result["content"]
        values[USER_RECENT_RAW_PLACEHOLDER] = raw_text
    if USER_AI_PREFERENCES_PLACEHOLDER in text:
        values[USER_AI_PREFERENCES_PLACEHOLDER] = (
            get_user_ai_preferences_content(
                user_id, pinned_node=system_node, usage=usage) or "")
    rendered = {p for p in _ARTIFACT_PLACEHOLDERS if p in text}
    if rendered:
        memory, scratchpad, intentions, index = get_user_artifacts_context(
            user_id, pinned_node=system_node, usage=usage,
            rendered=rendered, tools=chain_has_agentic_prompt([system_node]))
        values.update({
            USER_MEMORY_PLACEHOLDER: memory or "",
            USER_SCRATCHPAD_PLACEHOLDER: scratchpad or "",
            USER_INTENTIONS_PLACEHOLDER: intentions or "",
            USER_ARTIFACTS_INDEX_PLACEHOLDER: index or "(none)",
        })
    return values


# The user's documents a message is filled with: in an account set to None
# their {quote_ext:ID} markers stay as written (_hold_document_markers).
_DOCUMENT_PLACEHOLDERS = (
    USER_PROFILE_PLACEHOLDER, USER_TODO_PLACEHOLDER, USER_RECENT_PLACEHOLDER,
    USER_AI_PREFERENCES_PLACEHOLDER,
) + _ARTIFACT_PLACEHOLDERS


def _hold_document_markers(values, user_id):
    """*values* with the {quote_ext:ID} markers in the user's documents
    (profile, todo list, recent summary, AI preferences, memory,
    scratchpad, intentions, artifacts index) held, in an account whose
    Default AI usage is None: a saved reference has no AI usage of its
    own, and a document is not an entry the person quoted it in, so no
    later quote pass names or gives it; the caller's release puts the
    markers back as written. Every other account: *values* unchanged.
    render_system_message and the generation loop both call this, so the
    pre-warm and the reply send the same bytes."""
    if reference_markers_kept(user_id) is None:
        return values
    return {key: (hold_ext_quotes(value)
                  if key in _DOCUMENT_PLACEHOLDERS and isinstance(value, str)
                  else value)
            for key, value in values.items()}


def _guidance_values(user_id):
    """The flag-conditional guidance placeholders, each resolved when
    it occurs. render_system_message and the generation loop both fill
    them from here, so the two stay byte-identical (#187 cache prefix)."""
    return {
        SHARE_GUIDANCE_PLACEHOLDER: lambda _found: (
            render_share_guidance(flask_app.config, user_id)),
        EXTERNAL_GUIDANCE_PLACEHOLDER: lambda _found: (
            _external_guidance_for_user(user_id)),
    }


def volatile_prompt(text):
    """Whether a prompt's *text* carries a placeholder that is resolved
    again on every call: its render is not cached and not pre-warmed. A
    {quote_ext:ID} is volatile too: a cached render would replay the
    resolved reference on later turns without the licence hearing of it
    (#325 review)."""
    from backend.utils.news_glean import NEWS_ITEMS_PATTERN
    return bool(USER_EXPORT_PATTERN.search(text)
                or CA_TWEETS_PATTERN.search(text)
                or NEWS_ITEMS_PATTERN.search(text)
                or has_quotes(text) or has_ext_quotes(text))


def render_system_message(system_node, user_id, usage=None, patterns=(),
                          finish=release_quotes):
    """Render the system node's full message text exactly as the
    generation loop would (#192/#187).

    Used by the finalize pre-warm so the provider-cache warm and the
    real generation share byte-identical prefixes: the result is stored
    in the #192 Redis cache, and generation prefers those cached bytes.
    Only valid for prompts without volatile placeholders
    (volatile_prompt) — callers must check first, or fill them in
    themselves: *patterns* as in fill_placeholders, and *finish*, which
    resolves the quotes and releases the held markers. The rows the
    placeholders resolve to report to *usage* (a ContextUsage, #326).
    A system node that is not *user_id*'s own renders its personal
    placeholders empty, as the generation loop does. Whether the call
    has tools is read from the node's own prompt (an agentic prompt:
    the pre-warm's call), as _system_render_variant reads it.
    All placeholders are filled in one pass (fill_placeholders), so text
    filled in for one is never searched for another (#518).
    """
    owner = User.query.get(user_id)
    user_tz = owner.timezone if owner and owner.timezone else "UTC"
    author = system_node.user.username if system_node.user else "Unknown"
    time_prefix = local_stamp(
        system_node.updated_at or system_node.created_at, user_tz)
    text = f"{time_prefix} author {author}: {system_node.get_content_for_model()}"
    if node_is_users(system_node, user_id):
        values = _hold_document_markers(
            _own_system_values(text, system_node, user_id, usage), user_id)
    else:
        text = blank_personal_placeholders(text)
        values = {}
    values.update(_guidance_values(user_id))
    # Markers held in the recent raw window come back as written, as the
    # generation loop releases them (the same bytes).
    return system_block_text(finish(fill_placeholders(
        text, values, patterns)))


def system_block_text(text):
    """The system block without trailing whitespace. The ongoing-thread
    pre-warm sends the system block as the last content of its request,
    and Anthropic drops trailing whitespace there; generation sends the
    same block followed by the first message, where it stays. With a
    trailing newline the warm's cache entry ends one token short of the
    position generation looks up, and every ongoing-thread warm missed."""
    return text.rstrip()


def _note_in_render(usage, sys_text, node_ids, item_ids):
    """Report what the quote passes resolved inside the system message to
    *usage* (the ContextUsage its cached render's verdict is stored
    from, #326), under a placeholder of the prompt's text *sys_text*. A
    cached prompt's own text carries no marker, so whatever resolved
    came out of a placeholder's content, and a later turn served from
    the cache must carry that verdict too."""
    if not (node_ids or item_ids):
        return
    placeholder = next(
        (p for p in PERSONAL_PLACEHOLDERS if p in sys_text), None)
    if placeholder is None:
        return
    collector = usage.licence(placeholder)
    collector.note_nodes(node_ids, what="quoted node in the system prompt")
    collector.note_external(item_ids,
                            what="saved reference in the system prompt")


def system_render(system_node, user_id):
    """(text, why its own rows are not licensed for training or None, the
    marks of its rows, the ids of the entries in it) of the system message
    of a prompt without volatile placeholders: from the #192 cache, else
    rendered and stored there as the generation loop would. The pre-warm
    and the errands' private requests (utils/errand_private) ask here."""
    from backend.utils.prompt_cache import get_cached_render, store_render
    render_variant = _system_render_variant(system_node, user_id)
    cached = get_cached_render(
        flask_app.config, system_node, render_variant, user_id=user_id)
    if cached is not None:
        return cached.text, cached.unlicensed, cached.inputs, cached.nodes
    sys_content = system_node.get_content() or ""
    usage = ContextUsage()
    sys_text = render_system_message(system_node, user_id, usage=usage)
    # The render resolves only the placeholders in its own text, so this
    # is the same filtered verdict generation stores.
    unlicensed = usage.reason(sys_content)
    inputs = usage.inputs(sys_content)
    store_render(flask_app.config, system_node, sys_text, render_variant,
                 unlicensed=unlicensed, rows=usage.rows(sys_content),
                 references=usage.named_references, inputs=inputs,
                 user_id=user_id)
    return (sys_text, unlicensed, inputs,
            tuple(usage.rows(sys_content).get("node", ())))


@celery.task(name='backend.tasks.llm_completion.prewarm_anthropic_cache')
def prewarm_anthropic_cache(system_node_id, user_id, model_id,
                            transcript_so_far=None, recording_stamp_iso=None,
                            done_token=None):
    """Pre-warm the Anthropic prompt cache during voice finalize (#187);
    see _prewarm_anthropic_cache.

    *done_token*: the reply started after this warm waits for it
    (prompt_cache.wait_for_prewarm). The warm signals under it on every
    exit (wrote the cache, failed, skipped), so the reply never waits
    the full cap for a warm that gave up.
    """
    result = {"status": "failed"}
    try:
        result = _prewarm_anthropic_cache(
            system_node_id, user_id, model_id,
            transcript_so_far=transcript_so_far,
            recording_stamp_iso=recording_stamp_iso)
        return result
    finally:
        from backend.utils.prompt_cache import mark_prewarm_done
        mark_prewarm_done(flask_app.config, done_token, result)


@celery.task(name='backend.tasks.llm_completion.prewarm_live_call')
def prewarm_live_call(user_id, started_iso, parent_id=None):
    """Have the prompt of a live call that has just begun in the
    provider's cache before its first words end (Anthropic models only):
    the system prompt, with a call's tools and effort, which are part of
    what the cache compares. *parent_id*: the node the call goes on from;
    None: a new thread, whose first node does not exist yet.

    A thread without a prompt of its own gets one with the first entry:
    nothing to warm there. Nor where Loore reads only the thread
    (Circles): the call's replies carry no prompt."""
    with flask_app.app_context():
        try:
            from backend.tasks.streaming_transcription import (
                _find_thread_system_node, _reads_only_thread)
            from backend.utils.llm_nodes import voice_turn_model
            user = db.session.get(User, user_id)
            if user is None:
                return {"status": "skipped", "reason": "no_user"}
            parent = (db.session.get(Node, parent_id)
                      if parent_id is not None else None)
            system_node_id = None
            if _reads_only_thread(user_id, parent_id):
                return {"status": "skipped", "reason": "reads_only_thread"}
            if parent_id is not None:
                system_node = _find_thread_system_node(parent_id)
                if system_node is None:
                    return {"status": "skipped", "reason": "no_system_node"}
                system_node_id = system_node.id
            model_id = voice_turn_model(parent, user)
        except Exception:
            db.session.rollback()
            logger.warning("Live call: pre-warm not started", exc_info=True)
            return {"status": "failed"}
        return _prewarm_anthropic_cache(
            system_node_id, user_id, model_id, call_started=started_iso)


def _future_call_root(user_id, started_iso):
    """The first node of a call's new thread as live_call_turns.new_root
    will make it, for the render only: the caller rolls back. The same
    date, so the text begins with the same stamp and the recent window
    ends at the same moment."""
    from types import SimpleNamespace
    from backend.utils.live_call_turns import new_root
    user = db.session.get(User, user_id)
    return new_root(
        SimpleNamespace(started=datetime.fromisoformat(started_iso)), user,
        user.default_ai_usage or "none")


def _prewarm_anthropic_cache(system_node_id, user_id, model_id,
                             transcript_so_far=None, recording_stamp_iso=None,
                             call_started=None):
    """Pre-warm the Anthropic prompt cache during voice finalize (#187).

    Fired at the START of finalize, overlapping the trailing-batch
    transcription. Renders the system prefix (storing it in the #192 cache
    so generation reuses the exact bytes), then sends a max_tokens=1 request
    with cache breakpoints. Generation reads the warmed entries at 0.1x.

    Two modes:
    * **Fresh thread** (``transcript_so_far`` given) — warms the system
      block AND the transcript-so-far block; generation prefills only the
      final batch.
    * **Ongoing thread, >5-min recording** (``transcript_so_far`` omitted) —
      warms the **system block only**. The prior conversation sits between
      system and the transcript, so the two-block transcript warm doesn't
      transfer; the full-prefix warm is tracked in #224.

    *call_started* (a live call, prewarm_live_call): the system block only,
    with a call's tools and effort; with no *system_node_id* the thread is
    new and its first node is made for the render and rolled back.

    Every failure path is silent — a missed warm just means today's
    uncached behavior.
    """
    with flask_app.app_context():
        try:
            # The cap can flip between the dispatch in finalize and this
            # task; a capped user gets no reply, so the warm would be wasted.
            from backend.utils.spend import user_is_capped
            if user_is_capped(user_id):
                return {"status": "skipped", "reason": "spend_capped"}
            passing = call_started is not None and system_node_id is None
            system_node = (_future_call_root(user_id, call_started)
                           if passing else Node.query.get(system_node_id))
            if system_node is None:
                return {"status": "skipped", "reason": "no_system_node"}
            from backend.utils.privacy import can_user_access_node
            if not can_user_access_node(system_node, user_id, as_ai=True):
                return {"status": "skipped", "reason": "no_system_node"}
            # The warm sends the prompt (and a fresh thread's transcript,
            # which shares its ai_usage) to the model: not for an entry or
            # an account set to None (asked again now, after the dispatch).
            from backend.utils.privacy import (
                node_owner_id, owners_without_ai,
            )
            if (system_node.ai_usage not in AI_ALLOWED
                    or not account_allows_ai(User.query.get(user_id))
                    or owners_without_ai({node_owner_id(system_node)})):
                return {"status": "skipped", "reason": "ai_usage"}
            sys_content = system_node.get_content() or ""
            if volatile_prompt(sys_content):
                return {"status": "skipped", "reason": "volatile_prompt"}

            model_config = flask_app.config["SUPPORTED_MODELS"].get(model_id)
            if not model_config or model_config["provider"] != "anthropic":
                return {"status": "skipped", "reason": "not_anthropic"}

            if passing:
                # The node was made for the render only.
                from backend.utils.prompt_cache import (
                    call_render_key, store_render,
                )
                render_variant = _system_render_variant(system_node, user_id)
                usage = ContextUsage()
                sys_text = render_system_message(
                    system_node, user_id, usage=usage)
                # The render resolves only the placeholders in its own
                # text, so this is the same filtered verdict generation
                # stores.
                unlicensed = usage.reason(sys_content)
            else:
                sys_text, unlicensed, _inputs, _nodes = system_render(
                    system_node, user_id)

            key_type = determine_api_key_type([system_node], logger=logger)
            has_tools = chain_has_agentic_prompt([system_node])
            if passing:
                stored_for = call_render_key(
                    user_id, datetime.fromisoformat(call_started),
                    system_node.context_artifacts)
                db.session.rollback()
                store_render(flask_app.config, stored_for, sys_text,
                             render_variant, unlicensed=unlicensed,
                             rows=usage.rows(sys_content),
                             references=usage.named_references,
                             inputs=usage.inputs(sys_content),
                             user_id=user_id)
            # The render carries the user's own rows, each licensed by
            # its own ai_usage (#326).
            licence = PayloadLicence(
                key_type, logger=logger, label=f"Pre-warm {system_node_id}")
            if unlicensed:
                licence.to_chat(unlicensed)
            key_type = licence.key_type
            api_keys = get_api_keys_for_usage(flask_app.config, key_type)
            if not api_keys.get("anthropic"):
                return {"status": "skipped", "reason": "no_key"}

            # Always warm the system block (the big stable prefix). On a fresh
            # thread also warm the transcript-so-far as a second block; on an
            # ongoing thread warm system-only (#224).
            warm_messages = [
                {"role": "user", "content": [
                    {"type": "text", "text": sys_text,
                     "cache_control": {"type": "ephemeral"}},
                ]},
            ]
            if transcript_so_far and recording_stamp_iso:
                owner = User.query.get(user_id)
                user_tz = (owner.timezone if owner and owner.timezone
                           else "UTC")
                author = owner.username if owner else "Unknown"
                stamp = local_stamp(
                    datetime.fromisoformat(recording_stamp_iso), user_tz)
                warm_messages.append({"role": "user", "content": [
                    {"type": "text",
                     "text": f"{stamp} author {author}: {transcript_so_far}",
                     "cache_control": {"type": "ephemeral"}},
                ]})

            effort = {}
            if call_started is not None:
                found = call_effort(flask_app.config, model_id)
                effort = {"effort": found} if found else {}
            response = LLMProvider._call_anthropic(
                model_config["api_model"],
                warm_messages,
                api_keys["anthropic"],
                max_tokens=1,
                # SAME gated tool list generation uses, or the cached tool
                # prefix won't match and generation can't read the warm (#187).
                # A prompt without tools (session_helpers.
                # TOOLLESS_PROMPT_KEYS) is warmed without them, as its
                # replies are sent.
                tools=((gated_voice_tools if call_started is None
                        else call_tools)(flask_app.config)
                       if has_tools else None),
                **effort,
            )
            cache_write = response.get("cache_creation_input_tokens", 0)
            db.session.add(APICostLog(
                user_id=user_id,
                model_id=model_id,
                request_type="cache_warm",
                **llm_cost_log_fields(model_id, response),
            ))
            db.session.commit()
            logger.info("Cache pre-warm wrote %d tokens (node %s)",
                        cache_write, system_node_id)
            return {"status": "ok", "cache_write_tokens": cache_write}
        except Exception:
            if call_started is not None:
                db.session.rollback()
            logger.warning("Cache pre-warm failed; generation proceeds "
                           "uncached", exc_info=True)
            return {"status": "failed"}


@celery.task(base=LLMCompletionTask, bind=True)
def generate_llm_response(self, parent_node_id: int, llm_node_id: int, model_id: str, user_id: int,
                          source_mode: str = None, cache_split_offset: int = None, ca_live: bool = False,
                          prewarm_token: str = None, call: dict = None,
                          promised: bool = False, closing: bool = False):
    """
    Asynchronously generate an LLM response and update a placeholder node.

    Args:
        parent_node_id: ID of the parent node to respond to.
        llm_node_id: ID of the placeholder 'llm' node to update.
        model_id: Model identifier (e.g., "gpt-5", "claude-sonnet-4.5").
        user_id: ID of the user requesting the completion.
        source_mode: 'voice' or 'textmode' — which mode triggered this call.
        cache_split_offset: char offset splitting the latest voice
            transcript into [already-warmed prefix][final batch] blocks
            for provider prompt caching (#187). None = no split.
        prewarm_token: the cache pre-warm finalize sent for this reply
            (#187). The turn's first model call waits until that warm
            has finished (prompt_cache.wait_for_prewarm). None = no wait.
        call: a turn of a live call (docs/LIVE-CALL.md, with source_mode
            'voice'): ``{"started": iso, "silent": bool}``, and "then" with
            the last answer before a limit. The reply gets
            a call's settings and can be stopped or removed at any moment
            (utils/live_call_reply).
        promised: the usual reply after Stop, when Loore said during the
            live conversation that it would prepare a change then
            (live_call_text.PROMISED_LINE).
        closing: the closing turn after Stop (live_call_closing
            .ClosingReply): its words first, spoken as they are written, then
            its tools, in silence. All of it is one node, which goes away
            when there was nothing to say or do.
    """
    logger.info(f"Starting LLM completion task for parent {parent_node_id}, updating node {llm_node_id}, model={model_id}")

    with flask_app.app_context():
        if source_mode == "voice":
            voice_timing.mark(llm_node_id, "llm_task_start", model=model_id)
        parent_node = Node.query.get(parent_node_id)
        llm_node = Node.query.get(llm_node_id)

        call_reply = None
        if call is not None:
            if parent_node is None or llm_node is None:
                logger.info("Live call: reply %s is gone", llm_node_id)
                return {"status": "cancelled", "llm_node_id": llm_node_id}
            call_reply = CallReply(flask_app, llm_node, user_id, model_id,
                                   call)
            if not call_reply.begin():
                call_reply.clean_up()
                return {"status": "cancelled", "llm_node_id": llm_node_id}

        if not parent_node:
            raise ValueError(f"Parent node {parent_node_id} not found")
        if not llm_node:
            raise ValueError(f"LLM node {llm_node_id} not found")

        # A superseded feed poll: the admin's cancel-and-rerun
        # (routes/read.py) re-dispatched this node under a new task id
        # and revoked this one. If the revoke did not reach the worker,
        # stop here rather than submit a second batch for the node.
        this_task_id = getattr(getattr(self, "request", None), "id", None)
        if (this_task_id and llm_node.llm_task_id
                and llm_node.llm_task_id != this_task_id
                and llm_node.tool_calls_meta
                and '"_batch"' in llm_node.tool_calls_meta):
            logger.warning(
                "Node %s: task %s superseded by %s; not polling",
                llm_node_id, this_task_id, llm_node.llm_task_id)
            return {"status": "superseded", "llm_node_id": llm_node_id}

        # The node currently being generated: advances to each continuation
        # node inside the tool loop, so the failure handler below marks the
        # node actually in flight (not an already-completed interim step).
        current_node = llm_node
        # {ca_tweets}: the node's submitted batch, if any. While one is
        # submitted this run is a poll of it (or the collecting run), and
        # the error handler below re-queues instead of failing the node.
        batch_meta, batch_entry = _batch_meta(llm_node)
        batch_resp = None
        # The batch entries whose outcome this run saved: their files at
        # OpenAI are deleted in the finally below, outside the error
        # handler, so the task's soft limit striking during a delete
        # cannot mark a saved reply failed (#667).
        saved_batches = []
        # #367: a voice turn's TTS worker, speaking replies as they stream.
        speech_turn = None
        closing_reply = None
        if closing and llm_node is not None:
            closing_reply = ClosingReply(
                llm_node, user_id, flask_app.config, model_id, _is_proposal)
        # The app the turn was asked from (create_llm_placeholder stamps
        # it on the node), the platform label of an issue the turn files
        # (apply_github_issue). Read before the tool loop rewrites the
        # node's meta.
        client = (get_tool_meta_entry(llm_node, CLIENT_MARKER)
                  or {}).get("client")

        try:
            # The poll comes before anything else is loaded: one provider
            # call per poll, not the chain and the {ca_tweets} render
            # (~66k tokens, a duckdb scan, 6-13 s) 150+ times per batch.
            # Only the run that finds the batch ended goes on to build the
            # context it needs for ca_refs and the finalize.
            if batch_entry is not None:
                outcome, batch_resp = _ca_batch_poll(
                    self, llm_node, parent_node, batch_meta, batch_entry,
                    user_id)
                if outcome == "withdrawn":
                    saved_batches.append(batch_entry)
                    return {
                        'parent_node_id': parent_node_id,
                        'llm_node_id': llm_node_id,
                        'status': 'cancelled',
                        'reason': 'spend_cap',
                    }
                if outcome == "settled":
                    return {
                        'parent_node_id': parent_node_id,
                        'llm_node_id': llm_node_id,
                        'status': 'settled',
                    }

            # A batch that has ended is collected even for a user who hit
            # the spend cap meanwhile: by then the provider has processed
            # and billed it (a batch still queued is withdrawn by the poll
            # instead, see _ca_batch_poll), and the finalize logs the cost
            # either way. The cap gates new requests: the submit below.
            # A new run first sets the block from the spend recorded so
            # far: replies of the same account queued together then stop
            # once the earlier ones reach the limit, instead of all
            # running before the deferred check queued behind them.
            from backend.utils.spend import refresh_user_cap, user_is_capped
            if batch_resp is None:
                refresh_user_cap(user_id, flask_app.config)
            if batch_resp is None and user_is_capped(user_id):
                logger.warning(
                    "User %s is spend-capped; skipping LLM completion", user_id)
                if closing_reply is not None:
                    # Left out, which is no failure: the person is done.
                    closing_reply.leave()
                    return
                llm_node.llm_task_status = 'failed'
                db.session.commit()
                return

            # No reply where AI may not read, asked again when the run
            # starts: a setting can change while the task is queued, and a
            # re-dispatch (read rerun, resumed batch) does not pass through
            # create_llm_placeholder. A batch already sent is collected.
            if batch_entry is None:
                # Payments on (#438): no reply without the paid set, asked
                # again when the run starts (a subscription can end while
                # the task is queued, and a re-dispatch does not pass
                # through create_llm_placeholder).
                from backend.models import User as _User
                from backend.utils.subscriptions import (
                    ai_replies_allowed, subscription_required_message)
                owner = db.session.get(
                    _User, llm_node.human_owner_id or user_id)
                # With the thread: the first reflection of an account whose
                # free period has not started, within its limit (#849).
                if not ai_replies_allowed(owner, parent_id=parent_node_id,
                                          reply_id=llm_node_id):
                    logger.warning("Node %s: reply refused, no paid set "
                                   "(#438)", llm_node_id)
                    if closing_reply is not None:
                        closing_reply.leave()
                        return
                    llm_node.llm_task_status = 'failed'
                    if source_mode == "voice":
                        # A Voice turn whose access ended after its
                        # recording was saved: the text says so, and its
                        # code (llm-status ``error_code``) lets the Voice
                        # screen say it aloud instead of the error sound.
                        from backend.utils.subscriptions import (
                            paused_reason)
                        from backend.utils.voice_refusals import (
                            recording_kept_code)
                        reason = paused_reason(owner)
                        llm_node.llm_task_error = (
                            subscription_required_message(
                                owner, "recording"))
                        update_tool_meta(
                            llm_node, REFUSED_MARKER,
                            {"code": recording_kept_code(reason)},
                            append_if_missing=True)
                    else:
                        llm_node.llm_task_error = (
                            subscription_required_message(owner))
                    db.session.commit()
                    return {
                        'parent_node_id': parent_node_id,
                        'llm_node_id': llm_node_id,
                        'status': 'refused',
                        'reason': 'subscription_required',
                    }
                from backend.utils.llm_nodes import reply_refusal
                refused = reply_refusal(parent_node, user_id,
                                        llm_node.ai_usage)
                if refused is not None:
                    logger.warning(
                        "Node %s: reply refused, AI usage keeps the thread "
                        "away from AI", llm_node_id)
                    if closing_reply is not None:
                        closing_reply.leave()
                        return
                    llm_node.llm_task_status = 'failed'
                    llm_node.llm_task_error = refused.message
                    db.session.commit()
                    return {
                        'parent_node_id': parent_node_id,
                        'llm_node_id': llm_node_id,
                        'status': 'refused',
                        'reason': refused.code,
                    }

            def _progress(node, percent, status, save=True):
                """How far the reply is, for the pages that show it. Not
                in a live call: nobody reads it there, and each commit is
                part of the wait for the first word."""
                if call_reply is not None:
                    return
                self.update_state(state='PROGRESS', meta={
                    'progress': percent, 'status': status})
                if save:
                    node.llm_task_progress = percent
                    db.session.commit()

            # Update status on the new llm_node
            if call_reply is None:
                llm_node.llm_task_status = 'processing'
                llm_node.llm_task_progress = 10
                db.session.commit()
            if closing_reply is not None:
                closing_reply.begin(parent_node)
            if batch_resp is None and (closing_reply is None
                                       or closing_reply.aloud):
                speech_turn = _start_voice_tts_stream(
                    llm_node, user_id, source_mode,
                    **({"call": call_reply} if call_reply else {}),
                    **({"at_once": True} if closing_reply else {}))

            # Step 1: Build the chain of nodes for context
            _progress(llm_node, 20, 'Building context')

            # Circles: a reply in a shared thread reads the thread as
            # its requester does. A prompt node its author shared with
            # the requester is in the chain like any node they read,
            # and is filled with the requester's own artifacts
            # (shared_prompt_ids).
            # Circles: "Loore reads only this thread". The chain is cut to
            # the thread, without any prompt node, and below nothing is
            # filled in, no tool is offered and a quote resolves only when
            # everybody in the thread can read it. An entry in between that
            # its writer took back is left out, and the request says that
            # it was there (TAKEN_BACK_NOTICE).
            from backend.utils import circles as _cz
            from backend.utils.thread_of_two import is_opening
            thread_only = _cz.reply_reads_only_thread(llm_node)
            node_chain = without_unwritten(_load_node_chain(
                parent_node, user_id,
                in_shared_thread=llm_node.audience_root_id is not None,
                go_past=(_cz.part_of_thread(
                    parent_node.id, llm_node.audience_root_id) or ())
                if thread_only else ()))
            below_taken_back = frozenset()
            if thread_only:
                node_chain = _cz.thread_only_chain(
                    node_chain, llm_node.audience_root_id)
                if not node_chain:
                    raise UserMessageError(_cz.THREAD_CHANGED)
                below_taken_back = _cz.taken_back_above(
                    node_chain, llm_node.audience_root_id, user_id)
            # The nodes read as "deleted" notices, without their text
            # (#269): a continuation's re-check (_turn_still_readable)
            # does not count their owners' deletion again.
            from backend.utils.privacy import shown_as_deleted
            chain_placeholder_ids = {n.id for n in node_chain
                                     if shown_as_deleted(n, user_id)}
            circle_prompts = (frozenset() if thread_only else
                              shared_prompt_ids(llm_node, node_chain, user_id))
            # The prompts someone else wrote that act for the requester
            # in this reply (circles.others_prompts): a shared prompt, or
            # an agentic prompt the requester reads, shared or public.
            agreed_prompts = frozenset()
            if llm_node.audience_root_id is not None and not thread_only:
                _held = _cz.others_prompts(node_chain, user_id)
                agreed_prompts = frozenset(n.id for n in _held)
            if agreed_prompts and batch_entry is None:
                # Each prompt's text is read once and held: whether it
                # needs the requester's agreement (one of Loore's
                # defaults unedited does not, Peter 2026-11-12) and the
                # key are worked out from the text the reply is built
                # from, whatever happens to the prompt after this
                # (Node.hold_content). The requester agreed to exactly
                # the prompts that need it, as they were (the dialog
                # named what they fill). One edited or added since fills
                # nothing: the reply is not made, and the requester is
                # asked again.
                _texts = {}
                for n in _held:
                    _texts[n.id] = n.get_content() or ""
                    n.hold_content(_texts[n.id])
                _needed = {n.id: _texts[n.id] for n in _cz.agreement_prompts(
                    node_chain, user_id, texts=_texts)}
                if _needed and _acknowledged_reads_key(
                        llm_node) != _cz.prompts_key(_needed):
                    logger.warning(
                        "Node %s: the shared prompt changed after the "
                        "requester agreed; reply not made", llm_node_id)
                    llm_node.llm_task_status = 'failed'
                    llm_node.llm_task_error = _cz.AI_READS_CHANGED
                    llm_node.llm_task_progress = 100
                    db.session.commit()
                    return {
                        'parent_node_id': parent_node_id,
                        'llm_node_id': llm_node_id,
                        'status': 'refused',
                        'reason': _cz.AI_READS_CHANGED_CODE,
                    }
            # The artifact texts the model is given this turn, from the
            # prompt built below on (utils/artifact_copies): a write based
            # on a version edited in place since is refused.
            artifact_copies = ArtifactCopies.at_turn_start(user_id)

            def _fills(n):
                """*n*'s personal placeholders resolve in this reply:
                the user's own node, or a prompt shared with them in a
                circle. None where Loore reads only the thread."""
                return not thread_only and (
                    node_is_users(n, user_id) or n.id in circle_prompts)

            def _pins(n):
                """The node whose pinned versions a placeholder of *n*
                resolves from: *n* when it is the user's own. A shared
                prompt pins its author's versions, so it gives none and
                the user's latest are read."""
                return n if n is not None and node_is_users(
                    n, user_id) else None

            # Step 2: Build messages array
            _progress(llm_node, 30, 'Preparing messages')

            # All placeholder-detection passes below skip soft-deleted
            # ancestors — those are scrubbed in the message-build loop
            # below, so any placeholders inside their (still-in-DB during
            # grace) content would be acting on content the user has
            # asked to delete. The same for an ancestor hidden with its
            # owner's deleted account (#269).
            from backend.utils.privacy import shown_as_deleted

            def _gone(n):
                return shown_as_deleted(n, user_id)

            def _alive(n):
                return not _gone(n) and n.get_content()

            # Check if any node contains the {user_export} placeholder
            # Find the first node containing it to use its timestamp as cutoff
            # (the user's own nodes only: someone else's reads as empty).
            export_node = None
            export_placeholder_match = None
            for node in node_chain:
                if not _alive(node) or not _fills(node):
                    continue
                m = USER_EXPORT_PATTERN.search(node.get_content())
                if m:
                    export_node = node
                    export_placeholder_match = m.group(0)
                    break
            needs_export = export_node is not None
            export_params = parse_placeholder_params(export_placeholder_match) if export_placeholder_match else {}
            user_export_content = None

            # {ca_tweets?days=N} (PoC): the last N days of the Community
            # Archive corpus, rendered from the cached parquet snapshot.
            # The NEWEST alive prompt carrying it is the read this turn
            # may answer (a second read prompt attached under an earlier
            # read reply is a new read; the older prompt's placeholder
            # reads as a stub, its day was fed to the reply below it).
            # Rendered here, outside the retry loop; the newest of its
            # tweets that fit the prompt are kept once it is assembled
            # (#717: a day is now over a million tokens, more than the
            # thread limit lets a prompt hold).
            ca_node = None
            ca_placeholder_match = None
            ca_node_text = None
            for node in node_chain:
                if not _alive(node):
                    continue
                node_text = node.get_content()
                m = CA_TWEETS_PATTERN.search(node_text)
                if m:
                    ca_node = node
                    ca_placeholder_match = m.group(0)
                    ca_node_text = node_text
            # Only a read feeds the day in (the first reply under the
            # prompt, or one asked for directly under a read reply); a
            # chat turn about the picks gets a stub where the day was.
            ca_reply_ids = (read_reply_ids(node_chain)
                            if ca_node is not None else frozenset())
            ca_turn = (_ca_turn(node_chain, ca_node, parent_node, ca_reply_ids,
                                requested=_read_requested(llm_node))
                       if ca_node is not None else None)
            needs_ca = ca_turn in ("read", "read_again")
            if ca_turn is not None:
                logger.info("Node %s: {ca_tweets} turn is %r",
                            llm_node_id, ca_turn)
            # {news_items?days=N} (NEWS_GLEAN_V1, experimental): the news
            # glean, the twin of the read above for the last day of news
            # articles (utils/news_glean.py). The same turn rule over the
            # thread's news replies; a news read never also reads the
            # tweets. A news reply anywhere in the chain is given back to
            # the model by its articles on any later turn.
            from backend.utils import news_glean
            news_reply_ids = news_glean.news_reply_ids(node_chain)
            news_node, news_placeholder_match = None, None
            # The chain's text is searched (decrypted again) only while the
            # switch is on, or the thread holds a news prompt (by its
            # stamped key, no decrypt) or a news reply: with none of them
            # no reply reads news, and nothing else changes. With the
            # switch off a news prompt is still found, and its read refused.
            if (news_reply_ids or news_glean.news_glean_on(flask_app.config)
                    or any(n.prompt_key in news_glean.NEWS_PROMPT_KEYS
                           for n in node_chain)):
                news_node, news_placeholder_match = news_glean.find_news_node(
                    node_chain, _alive,
                    source=news_glean.requested_source(llm_node))
            news_turn = (_ca_turn(node_chain, news_node, parent_node,
                                  news_reply_ids,
                                  requested=news_glean.news_requested(
                                      llm_node))
                         if news_node is not None else None)
            needs_news = (news_turn in ("read", "read_again")
                          and not needs_ca and batch_entry is None)
            # "news" or "world_risks" (utils/world_risks.py): the World
            # risks glean runs on the same machinery, with its own list.
            news_source = news_glean.source_of(news_placeholder_match)
            from backend.utils import world_risks
            is_world_risks = news_source == "world_risks"
            if news_turn is not None:
                logger.info("Node %s: {%s} turn is %r", llm_node_id,
                            news_source, news_turn)
            if thread_only and (needs_ca or needs_news):
                # Refused before the reply is made (create_llm_placeholder);
                # here for one the setting reached since.
                raise UserMessageError(_cz.GLEAN_IN_THREAD_MESSAGE)
            if needs_news:
                from backend.utils.hidden_rows import account_on_hold
                if account_on_hold(llm_node.human_owner_id or user_id):
                    llm_node.llm_task_status = 'failed'
                    llm_node.llm_task_error = READ_ON_HOLD_TEXT
                    llm_node.llm_task_progress = 100
                    db.session.commit()
                    return {
                        'parent_node_id': parent_node_id,
                        'llm_node_id': llm_node_id,
                        'status': 'refused',
                        'reason': 'writing_on_hold',
                    }
                # Like a read: never under the agentic prompt.
                node_chain, dropped = strip_agentic_prompts(
                    node_chain, keep=news_node)
                if dropped:
                    logger.info(
                        "News glean for node %s: dropped agentic prompt "
                        "node(s) %s from the context", llm_node_id,
                        [n.id for n in dropped])
            if needs_ca and batch_entry is None:
                from backend.utils.hidden_rows import account_on_hold
                if account_on_hold(llm_node.human_owner_id or user_id):
                    # The owner's account is being deleted (#269): no Read
                    # runs for it, like the other background jobs. A
                    # waiting "Delete all my content" does not stop one:
                    # it reads only what was written since (#590).
                    logger.info("Node %s: Read not run, the owner's account "
                                "is being deleted", llm_node_id)
                    llm_node.llm_task_status = 'failed'
                    llm_node.llm_task_error = READ_ON_HOLD_TEXT
                    llm_node.llm_task_progress = 100
                    db.session.commit()
                    return {
                        'parent_node_id': parent_node_id,
                        'llm_node_id': llm_node_id,
                        'status': 'refused',
                        'reason': 'writing_on_hold',
                    }
            if needs_ca:
                # A read runs against the user's own conversation, never
                # under the agentic system prompt: it is a batch judgement
                # against a schema, and a Voice / Text mode thread's
                # tools, mode notes and persona have nothing to do with
                # judging tweets. Drop every agentic prompt node wherever
                # it sits (a root, or one attached mid-thread) and keep
                # the messages around it, so the read still sees the
                # sharing that came before an agentic session started
                # under it. A chat turn keeps the chain as it is: a
                # conversation about the picks is a Text-mode session
                # that happens to hold the read (the reply box under a
                # read reply attaches the textmode prompt when none sits
                # above, POST /textmode/from-node), so what the user says
                # there can move their intentions and memory (#323).
                node_chain, dropped = strip_agentic_prompts(
                    node_chain, keep=ca_node)
                if dropped:
                    logger.info(
                        "Read thread for node %s: dropped agentic prompt "
                        "node(s) %s from the context", llm_node_id,
                        [n.id for n in dropped])
            ca_tweets_content = None
            ca_refs = None
            ca_stats = None
            # #717: the render is fitted to the prompt once it is
            # assembled (before the first call, below): the newest of its
            # tweets that fit. ca_fit_render is set while that is owed;
            # ca_gleaned holds what earlier reads in the thread read of
            # this window (left out, so this read takes the next older
            # tweets), and ca_counted the fitted prompt's count.
            ca_fit_render = False
            ca_gleaned = frozenset()
            ca_counted = None
            if needs_ca:
                from backend.tasks.imports import snapshot_dir_for
                from backend.utils import community_archive as ca
                # Gate on the EFFECTIVE placeholder: the pre-flight in
                # create_llm_placeholder only sees the parent entry, not
                # an older message or the thread's system prompt. A
                # non-admin's read comes only from a glean's read prompt,
                # and only while they glean (#435).
                from backend.utils.glean import read_turn_allowed
                if not read_turn_allowed(User.query.get(user_id), ca_node):
                    raise UserMessageError(ca_tweets_denied_message())
                # Only admins may change the window or scope (Peter,
                # 2026-10-14): every {ca_tweets} on the prompt must be
                # the default unless both its owner and the user the
                # reply is for are admins. Before anything is rendered
                # or sent.
                for ca_user in (User.query.get(user_id), User.query.get(
                        ca_node.human_owner_id or ca_node.user_id)):
                    check_ca_tweets_options(ca_node_text, ca_user)
                ca_params = parse_placeholder_params(ca_placeholder_match)
                ca_days = parse_ca_tweets_days(
                    ca_params, placeholder=ca_placeholder_match)
                ca_scope = parse_ca_tweets_scope(
                    ca_params, placeholder=ca_placeholder_match)
                ca_snapshot_dir = snapshot_dir_for(flask_app.config)
                # Never feed the reader their own tweets back as picks.
                ca_owner = User.query.get(user_id)
                ca_follows = None
                if ca_scope == "follows":
                    ca_follows = ca.following_handles(
                        ca_snapshot_dir,
                        ca_owner.username if ca_owner else "")
                    if ca_follows is None:
                        raise UserMessageError(
                            "{ca_tweets} scope=follows needs a saved list "
                            "of the accounts you follow, and there is none "
                            "for your account yet.")
                if batch_resp is not None and llm_node.feed_render is not None:
                    # The collecting run of a pinned batch: its picks
                    # resolve against the render the batch was made
                    # from (_collect_feed_reply); nothing is rendered.
                    ca_refs = CA_REFS_PINNED
                    ca_tweets_content = CA_TWEETS_STUB
                else:
                    ca_seen = set()
                    if batch_resp is None:
                        # A read about to be sent reads the export in the
                        # cache and never waits for a newer one to
                        # download (~900 MB; a glean is a live call, the
                        # user waits, #435): the refresh is queued in the
                        # background for the next read. Leave out what
                        # the reader has already seen.
                        request_snapshot_refresh(ca_snapshot_dir, log=logger)
                        # A stale export is read from API v1's cached day
                        # instead, when there is one (#688).
                        ca_source_dir = glean_source_dir(
                            ca_snapshot_dir, ca_days)
                        ca_seen = seen_tweet_ids(user_id)
                        # #717: and what the earlier reads in this thread
                        # read of this window, live or batch alike: this
                        # read takes the next older tweets.
                        ca_gleaned = gleaned_tweet_ids(
                            node_chain, ca_reply_ids, user_id,
                            ca.snapshot_export_id(ca_source_dir),
                            ca_days, ca_scope)
                    else:
                        # A batch submitted before renders were pinned;
                        # re-render the day as it was rendered then (no
                        # seen filter) so its numbers still match.
                        ca_source_dir = ca_snapshot_dir
                    try:
                        ca_tweets_content, ca_stats, ca_refs = ca.render_recent_tweets(
                            ca_source_dir, days=ca_days,
                            exclude_usernames=[ca_owner.username,
                                               ca_owner.prefilled_handle]
                            if ca_owner else (),
                            include_usernames=ca_follows,
                            exclude_tweet_ids=ca_seen,
                            skip_tweet_ids=ca_gleaned)
                    except ca.CommunityArchiveError as e:
                        # No export cached yet (a fresh machine or data
                        # volume): queue the first fetch, and give the
                        # user a reason in plain words. The exception's
                        # text names the server's snapshot path: logged,
                        # never the reason line (#435 review).
                        logger.warning("Node %s: no archive to render: %s",
                                       llm_node_id, e)
                        if not ca.snapshot_export_id(ca_snapshot_dir):
                            request_snapshot_refresh(
                                ca_snapshot_dir, log=logger, first_copy=True)
                        raise ArchiveNotReady() from e
                    logger.info(
                        "Rendered %s for node %s: %s (~%d tokens)",
                        ca_placeholder_match, ca_node.id, ca_stats,
                        approximate_token_count(ca_tweets_content))
                    if batch_resp is None:
                        # One run renders into a reply: a run another one
                        # has replaced since it started (the admin's
                        # rerun) stops here instead of rendering the day
                        # into the same reply a second time.
                        if _superseded(llm_node, this_task_id):
                            logger.warning(
                                "Node %s: task %s superseded; not rendering",
                                llm_node_id, this_task_id)
                            return {"status": "superseded",
                                    "llm_node_id": llm_node_id}
                        if ca_gleaned and not (ca_stats or {}).get("tweets"):
                            # #717: the thread's earlier reads have read
                            # all of this window. Said plainly, no model
                            # call, nothing billed; a new window (the
                            # next export) starts again at its newest.
                            logger.info(
                                "Node %s: the thread has read all %d "
                                "tweets of export %s; refused before any "
                                "call", llm_node_id, len(ca_gleaned),
                                (ca_stats or {}).get("export_id"))
                            llm_node.llm_task_status = 'failed'
                            llm_node.llm_task_error = GLEAN_DAY_DONE_MESSAGE
                            llm_node.llm_task_progress = 100
                            llm_node.streaming_content = None
                            update_tool_meta(llm_node, REFUSED_MARKER,
                                             {"code": GLEAN_DAY_DONE_CODE},
                                             append_if_missing=True)
                            db.session.commit()
                            if speech_turn is not None:
                                speech_turn.abort()
                            return {
                                'parent_node_id': parent_node_id,
                                'llm_node_id': llm_node_id,
                                'status': 'refused',
                                'reason': GLEAN_DAY_DONE_CODE,
                            }
                        # The newest of these tweets that fit the prompt
                        # are kept once it is assembled, and that list's
                        # numbering is pinned then (record_feed_render),
                        # in the commit before the first call or submit.
                        ca_fit_render = isinstance(ca_refs, dict)

            # The news glean's list (NEWS_GLEAN_V1): the last *days* of
            # articles, newest first, less what the user has been shown as
            # picks and what the thread's earlier news gleans listed. Fitted
            # to the prompt once it is assembled and pinned then
            # (NewsRender), like the tweets' list.
            news_content = None
            news_refs = None
            news_stats = None
            news_days = news_glean.NEWS_ITEMS_DEFAULT_DAYS
            news_fit_render = False
            # NEWS_GLEAN_STEPS: 2 = a broad shortlist over the day's list,
            # then the strict read over the shortlist's texts; done once
            # per run (news_step_one_done), before the reply's own call.
            news_steps = news_glean.news_glean_steps(flask_app.config)
            news_step_one_done = False
            if needs_news:
                news_user = User.query.get(user_id)
                if not news_glean.news_turn_allowed(news_user, news_node,
                                                    source=news_source):
                    raise UserMessageError(
                        world_risks.DENIED_MESSAGE if is_world_risks
                        else news_glean.NEWS_DENIED_MESSAGE)
                if is_world_risks and not world_risks.available(news_user):
                    raise UserMessageError(world_risks.DENIED_MESSAGE)
                gleaned = news_glean.gleaned_news_ids(
                    node_chain, news_reply_ids, user_id)
                if is_world_risks:
                    news_content, news_stats, news_refs = (
                        world_risks.render_recent_items(
                            exclude_external_ids=news_glean.seen_news_ids(
                                user_id, kind=world_risks.PICK_KIND),
                            skip_external_ids=gleaned))
                else:
                    news_days = news_glean.parse_news_days(
                        news_placeholder_match)
                    news_content, news_stats, news_refs = (
                        news_glean.render_recent_news(
                            days=news_days,
                            exclude_external_ids=news_glean.seen_news_ids(
                                user_id),
                            skip_external_ids=gleaned))
                logger.info("Rendered %s for node %s: %s (~%d tokens)",
                            news_placeholder_match, news_node.id,
                            {k: v for k, v in news_stats.items()
                             if k in ("articles", "feeds", "excluded",
                                      "skipped")},
                            approximate_token_count(news_content))
                if _superseded(llm_node, this_task_id):
                    return {"status": "superseded",
                            "llm_node_id": llm_node_id}
                if not news_refs:
                    # Nothing to read: refused before any call, nothing
                    # billed. Either the thread's earlier news gleans
                    # listed everything, or nothing has been collected.
                    done = bool(news_stats.get("skipped"))
                    if is_world_risks:
                        code = (world_risks.DONE_CODE if done
                                else world_risks.NONE_CODE)
                        message = (world_risks.DONE_MESSAGE if done
                                   else world_risks.NONE_MESSAGE)
                    else:
                        code = (news_glean.NEWS_DONE_CODE if done
                                else news_glean.NEWS_NONE_CODE)
                        message = (news_glean.NEWS_DONE_MESSAGE if done
                                   else news_glean.NEWS_NONE_MESSAGE)
                    llm_node.llm_task_status = 'failed'
                    llm_node.llm_task_error = message
                    llm_node.llm_task_progress = 100
                    llm_node.streaming_content = None
                    update_tool_meta(llm_node, REFUSED_MARKER, {"code": code},
                                     append_if_missing=True)
                    db.session.commit()
                    if speech_turn is not None:
                        speech_turn.abort()
                    return {
                        'parent_node_id': parent_node_id,
                        'llm_node_id': llm_node_id,
                        'status': 'refused',
                        'reason': code,
                    }
                news_fit_render = True

            # Every context artifact is pinned to a per-session snapshot.
            # The node carrying a placeholder also carries a
            # NodeContextArtifact row recording the exact artifact version
            # that was current when it was created (written by
            # attach_context_artifacts for agentic system nodes, and by
            # sync_context_artifacts for ad-hoc placeholders in user
            # messages). We resolve each artifact from that recorded version
            # — the same source of truth the data export reads — so the
            # whole system prefix presents one coherent point-in-time view
            # for the life of the session: logically consistent within a
            # session and byte-identical across turns (a pre-condition for
            # prompt caching, #187). Before #191, profile / recent-context /
            # todo / AI-prefs were re-fetched "latest now" each turn and
            # drifted mid-thread; only the 10k-raw window was pinned (and it
            # still is, via recent_raw_node.created_at — it's a rolling
            # token window, not a single versioned row).
            # #192: the system node's rendered text is byte-identical
            # across turns (#191 pinning), so render once and reuse via
            # Redis. A hit also lets us skip the heavy artifact fetches
            # when their placeholders live only in the system prompt.
            from backend.utils.prompt_cache import (
                get_cached_render, store_render,
            )
            system_node = next(
                (n for n in node_chain
                 if not _gone(n) and n.has_artifact("prompt")),
                None)
            # Whether this call has tools (an agentic chain): the recent
            # raw window and the render cache key depend on it. The
            # prompts that act in this reply (privacy.acting_prompts): in
            # a reply written in a shared thread a deleted prompt turns no
            # tools on, the rule the agreement before it is worked out by.
            from backend.utils.privacy import acting_prompts
            chain_tools = not thread_only and _is_agentic_prompt(acting_prompts(
                node_chain, user_id,
                in_shared_thread=llm_node.audience_root_id is not None))
            system_render_cacheable = False
            cached_system_render = None
            # Why the cached render's own rows are not licensed for
            # training, or None (#326) — replayed into the licence below.
            cached_system_unlicensed = None
            # The saved references a cached render's window names
            # (prompt_cache.CachedRender.references).
            cached_system_references = ()
            # The entries it holds, quoted ones among them.
            cached_system_nodes = ()
            # Its rows' unlicensed input kinds (#689), replayed with it.
            cached_system_inputs = ()
            if system_node is not None:
                _sys_text = system_node.get_content() or ""
                # Volatile placeholders are resolved again on every call.
                # Nor a shared prompt rendered for a member: it reads
                # the member's latest artifacts, not pinned versions, so
                # a stored render would go stale. (A stored render is
                # keyed by user either way, _system_render_variant.)
                # Nor any prompt someone else wrote that acts here
                # (held above, agreed to or a default): the reply is
                # built from the text held there, never from a render
                # made of another.
                system_render_cacheable = (
                    system_node.id not in circle_prompts
                    and system_node.id not in agreed_prompts
                    and not volatile_prompt(_sys_text)
                )
                render_variant = _system_render_variant(
                    system_node, user_id, tools=chain_tools)
                if system_render_cacheable:
                    _cached = get_cached_render(
                        flask_app.config, system_node, render_variant,
                        user_id=user_id,
                        call_root=(call_reply.render_key(system_node)
                                   if call_reply is not None else None))
                    if _cached is not None:
                        cached_system_render = _cached.text
                        cached_system_unlicensed = _cached.unlicensed
                        cached_system_references = _cached.references
                        cached_system_inputs = _cached.inputs
                        cached_system_nodes = _cached.nodes

            def _placeholder_node(placeholder):
                """The first of the user's own nodes carrying
                *placeholder*: its pins are the versions the reply
                renders. Someone else's node never resolves one (its
                placeholders read as empty, blank_personal_placeholders)."""
                for n in node_chain:
                    if cached_system_render is not None and n is system_node:
                        continue  # already rendered — no fetch needed
                    if (_alive(n) and _fills(n)
                            and placeholder in n.get_content()):
                        return n
                return None

            profile_node = _placeholder_node(USER_PROFILE_PLACEHOLDER)
            needs_profile = profile_node is not None
            user_profile_content = None

            todo_node = _placeholder_node(USER_TODO_PLACEHOLDER)
            needs_todo = todo_node is not None
            user_todo_content = None

            recent_node = _placeholder_node(USER_RECENT_PLACEHOLDER)
            needs_recent = recent_node is not None
            recent_raw_node = _placeholder_node(USER_RECENT_RAW_PLACEHOLDER)
            needs_recent_raw = recent_raw_node is not None
            user_recent_content = None
            user_recent_raw_content = None

            ai_prefs_node = _placeholder_node(USER_AI_PREFERENCES_PLACEHOLDER)
            needs_ai_prefs = ai_prefs_node is not None
            user_ai_preferences_content = None

            # User artifacts (#158) — memory/scratchpad content + index.
            # All three placeholders resolve from one pinned snapshot.
            artifacts_node = (
                _placeholder_node(USER_MEMORY_PLACEHOLDER)
                or _placeholder_node(USER_SCRATCHPAD_PLACEHOLDER)
                or _placeholder_node(USER_INTENTIONS_PLACEHOLDER)
                or _placeholder_node(USER_ARTIFACTS_INDEX_PLACEHOLDER)
            )
            needs_artifacts = artifacts_node is not None
            user_memory_content = None
            user_scratchpad_content = None
            user_intentions_content = None
            user_artifacts_index = None

            # Check if any node contains {quote:ID} placeholders
            needs_quotes = any(
                has_quotes(node.get_content())
                for node in node_chain if _alive(node)
            )
            if needs_quotes:
                logger.info("Detected {quote:ID} placeholders in conversation chain")

            # The user's own rows each placeholder resolves to, by their
            # own ai_usage; the licence hears them once it exists (#326).
            context_usage = ContextUsage()

            if needs_profile:
                profile_obj = get_user_profile_content(
                    user_id, pinned_node=_pins(profile_node),
                    usage=context_usage
                )
                if profile_obj:
                    # Metadata already baked into stored content
                    user_profile_content = profile_obj.get_content()

            if needs_todo:
                user_todo_content = get_user_todo_content(
                    user_id, pinned_node=_pins(todo_node),
                    usage=context_usage
                )

            if needs_recent:
                rc = get_user_recent_content(
                    user_id, pinned_node=_pins(recent_node),
                    usage=context_usage
                )
                if rc:
                    # Metadata already baked into stored content
                    user_recent_content = rc.get_content()

            if needs_recent_raw:
                raw_cutoff = (recent_raw_node.created_at
                              if _pins(recent_raw_node) else None)
                raw_result = get_user_recent_raw_content(
                    user_id, created_before=raw_cutoff, usage=context_usage,
                    reference_titles=_recent_raw_reference_lines(
                        chain_tools),
                )
                if raw_result:
                    # Raw data is dynamic — add metadata on the fly
                    user_recent_raw_content = format_date_metadata(
                        covers_start=raw_result.get("earliest"),
                        covers_end=raw_result.get("latest"),
                        tokens=raw_result.get("token_count"),
                    ) + raw_result["content"]

            if needs_ai_prefs:
                user_ai_preferences_content = get_user_ai_preferences_content(
                    user_id, pinned_node=_pins(ai_prefs_node),
                    usage=context_usage
                )

            if needs_artifacts:
                (user_memory_content, user_scratchpad_content,
                 user_intentions_content,
                 user_artifacts_index) = get_user_artifacts_context(
                    user_id, pinned_node=_pins(artifacts_node),
                    usage=context_usage,
                    rendered={p for p in _ARTIFACT_PLACEHOLDERS
                              if _placeholder_node(p) is not None},
                    tools=chain_tools,
                )

            # Detect if this is an agentic session (enables tools)
            is_agentic = chain_tools
            # A Voice / Text session under a prompt without tools (the
            # first letters' reflection): no tool, no proposal, cached
            # like an agentic one, and told the mode (TOOLLESS_MODE_NOTES).
            toolless_session = (not is_agentic and not thread_only
                                and chain_has_toolless_prompt(node_chain))
            if call_reply is not None:
                call_reply.tools = is_agentic
            # A first reflection before the free period starts, invited or
            # not: the reply's output ceiling (the model's room to think
            # plus the visible reply) and its visible length, ended at a
            # sentence (utils/free_period.reflection_caps); None otherwise.
            reflection_caps = (
                _first_reflection_caps(llm_node.human_owner_id or user_id,
                                       parent_node_id)
                if toolless_session else None)
            reflection_output_cap = (reflection_caps.output
                                     if reflection_caps else None)
            reflection_reply_cap = (reflection_caps.reply
                                    if reflection_caps else None)
            # A reply others can read, in someone else's thread: no tool,
            # no earlier tool result delivered again, no proposal (#483).
            # Nor in a thread Loore reads alone (thread_only).
            in_others_thread = thread_only or _reply_in_others_thread(
                llm_node, parent_node, node_chain, system_node, user_id)
            # semantic_search / read_full are on for everyone under the env
            # killswitch (#329); the "External references" Account toggle
            # only decides, inside the handler, whether the search also
            # returns saved references. The pre-warm builds the same
            # config-only list so the cached tool prefix matches (#187).
            agentic_tools = (
                (gated_voice_tools(flask_app.config) if call_reply is None
                 # A live call reads and changes nothing.
                 else call_tools(flask_app.config))
                if is_agentic and not in_others_thread else None)
            # The history holds text the requester did not write (another
            # person's node or quote, a saved reference, a Glean reply's
            # picks): this reply's calls that write their data directly
            # wait for their approval (Peter, 2026-11-12). Known before
            # the first call; the tools offered and the prompt are the
            # same either way.
            write_hold = None
            if agentic_tools:
                from backend.utils.foreign_text import history_by_others
                from backend.utils.tool_approvals import ApprovalHold
                write_hold = ApprovalHold(
                    history_by_others(node_chain, user_id,
                                      read_reply_ids=(ca_reply_ids
                                                      | news_reply_ids)),
                    turn_node_id=llm_node.id)
                if write_hold:
                    logger.info(
                        "Node %s: history holds text by others (%s); "
                        "direct writes wait for approval", llm_node_id,
                        ", ".join(write_hold.kinds))

            # Check for pending drafts and inject context notes: only
            # proposals the user can accept (utils/proposals).
            # Not in a live call, nor the proposals' statuses below: a reply
            # there is often dropped, and the note would be with it. They
            # come with the first reply after the call.
            pending_draft_note = None
            if is_agentic and not in_others_thread and call_reply is None:
                pending = _find_pending_todo_draft(node_chain, user_id)
                if pending and is_own_live_proposal(
                        Node.query.get(pending.parent_id), user_id,
                        "todo_pending"):
                    pending_draft_note = (
                        f"[todo-proposal:{pending.parent_id}: pending "
                        f"confirmation. The user can say 'apply the "
                        f"changes' to confirm.]"
                    )
                pending_issue = _find_pending_github_issue_draft(
                    node_chain, user_id
                )
                if pending_issue and is_own_live_proposal(
                        Node.query.get(pending_issue.parent_id), user_id,
                        "github_issue_pending"):
                    issue_note = (
                        f"[issue-proposal:{pending_issue.parent_id}: "
                        f"pending confirmation. The user can say "
                        f"'yes create it' or 'file that issue' "
                        f"to confirm.]"
                    )
                    if pending_draft_note:
                        pending_draft_note += "\n" + issue_note
                    else:
                        pending_draft_note = issue_note

            if needs_export:
                # Defense-in-depth log only: validate_user_export_placeholders
                # runs upstream in create_llm_placeholder and aborts the
                # request before this task is dispatched. Reaching this
                # branch with unknown keys would mean someone bypassed
                # the factory — log so it's visible, but proceed
                # (engaged_threads + None budget is the safe default).
                warn_unknown_user_export_keys(
                    export_params,
                    user_id=user_id,
                    placeholder=export_placeholder_match,
                    log=logger,
                )
                # None = full archive; the retry loop converges if the
                # prompt overflows. A user-supplied max_export_tokens
                # becomes the initial budget instead.
                max_export_tokens = parse_max_export_tokens(
                    export_params.get('max_export_tokens'),
                    user_id=user_id,
                    placeholder=export_placeholder_match,
                    log=logger,
                )
                if not node_is_users(export_node, user_id):
                    # Circles: {user_export} in a prompt someone else
                    # shared (the requester agreed to it in the dialog)
                    # reads at most OTHERS_PROMPT_EXPORT_TOKENS of the
                    # requester's archive, on every plan, whatever the
                    # prompt asks for. In the requester's own prompts
                    # nothing changes.
                    from backend.utils.circles import (
                        OTHERS_PROMPT_EXPORT_TOKENS as _cap)
                    max_export_tokens = (
                        _cap if max_export_tokens is None
                        else min(max_export_tokens, _cap))
                export_days = parse_days(
                    export_params.get('days'),
                    user_id=user_id,
                    placeholder=export_placeholder_match,
                    log=logger,
                )
                # Plan gate on the EFFECTIVE placeholder (first alive node
                # in chain order — an older message or the thread's
                # system prompt, which the pre-flight in
                # create_llm_placeholder cannot see without decrypting
                # every ancestor). Refused before any export is built:
                # the node fails with the user-facing message, which the
                # thread page and voice hook toast from llm_task_error.
                export_owner = User.query.get(user_id)
                if not export_budget_allowed(
                        max_export_tokens,
                        unrestricted_allowed=bool(
                            export_owner
                            and export_owner.has_unrestricted_export)):
                    logger.warning(
                        "Refused unrestricted {user_export} in task for "
                        "user_id=%s node=%s placeholder=%r budget=%r",
                        user_id, export_node.id if export_node else None,
                        export_placeholder_match, max_export_tokens,
                    )
                    raise UserExportValidationError(
                        unrestricted_export_message())

            # Determine which API key to use based on ai_usage settings
            key_type = determine_api_key_type(node_chain, logger=logger)
            if ca_turn is not None and key_type != 'chat':
                # Every turn of a read thread carries other people's
                # public tweets, which Loore has no licence to train on:
                # a read renders the day, and a chat turn re-sends the
                # earlier picks (the reply's {quote_ext:ID} markers
                # resolve to the tweets). The read nodes' own 'chat'
                # usage does not decide this — determine_api_key_type
                # reads user nodes only, so the placeholder's
                # FEED_AI_USAGE never reaches it and the prompt node's
                # is one vote among the chain's. A thread whose user
                # nodes are all 'train' (a read prompt from before #307,
                # or a read further, which attaches no prompt of its
                # own) would otherwise go out on the train key.
                logger.info(
                    "Node %s: read thread (turn %r); forcing chat keys "
                    "over the chain's %r", llm_node_id, ca_turn, key_type)
                key_type = 'chat'
            if key_type != 'chat' and _carries_circle_text(
                    node_chain, llm_node):
                # Circles: circle text never goes out on the training
                # key, whatever the nodes' ai_usage and whoever asks
                # (the author in her own thread too): it was shared with
                # people, not with training.
                logger.info(
                    "Node %s: circle-shared thread; forcing chat keys "
                    "over the chain's %r", llm_node_id, key_type)
                key_type = 'chat'
            if (ca_turn in ("read", "read_again")
                    and llm_node.ai_usage == 'train'):
                # The recommendation reply presents the picks, quoting
                # the tweets verbatim: it is 'chat' by construction
                # (#362). create_llm_placeholder already stamps it by the
                # same rule; this catches a placeholder made another way
                # (a PoC read prompt it could not see), and the
                # continuation nodes below copy it. A chat turn keeps the
                # thread's setting: its call is on the chat key above,
                # the stored value is the user's.
                llm_node.ai_usage = FEED_AI_USAGE
            if ((news_turn is not None or news_reply_ids)
                    and key_type != 'chat'):
                # The news glean's twin of the rule above: a news read
                # lists third-party articles, a later turn re-sends the
                # picked ones (their summaries), and none of it may reach
                # the training key.
                logger.info(
                    "Node %s: news thread (turn %r); forcing chat keys "
                    "over the chain's %r", llm_node_id, news_turn, key_type)
                key_type = 'chat'
            if needs_news and llm_node.ai_usage == 'train':
                llm_node.ai_usage = FEED_AI_USAGE
            # That verdict is the chain's. What the chain's text resolves
            # to — quoted nodes, saved references, what a tool pulls in
            # mid-turn — joins the payload below and reports here; the
            # keys are re-read from it before every provider call (#325).
            licence = PayloadLicence(
                key_type, logger=logger, label=f"Node {llm_node_id}",
                requester_id=user_id)
            # X API posts, or replies written from them, in the chain
            # itself: no reply written from it may pass them on for
            # training (#689). The same for text written from another
            # person's writing in a shared thread (CIRCLE_INPUT).
            licence.mark(*chain_inputs(node_chain))
            # Circles: the chain holds another person's writing in a
            # shared thread (the entry for a reader, a reader's reply for
            # the author): what this turn writes, the reply and any
            # document a tool writes, is Chat at most, for good.
            if others_circle_writing(node_chain, user_id):
                licence.to_chat("the chain holds another person's writing "
                                "in a shared thread", CIRCLE_INPUT)
            # The user's own rows the placeholders resolved to, and those
            # a cached system render carries (#326). Each resolved
            # placeholder is in the payload: it was fetched because an
            # alive node carries it.
            for _unlicensed in (context_usage.reason(),
                                cached_system_unlicensed):
                if _unlicensed:
                    licence.to_chat(_unlicensed)
            licence.mark(*context_usage.inputs(), *cached_system_inputs)
            key_type = licence.key_type
            api_keys = get_api_keys_for_usage(flask_app.config, key_type)

            # Scan all proposals across the chain for status injection.
            # Refreshes from DB to pick up async merge updates. A
            # retrieval from last turn is re-resolved into the payload
            # here, so this runs once the licence exists.
            proposal_notes = []
            proposal_to_mark = []
            inline_shown = set()
            if is_agentic and not in_others_thread:
                if call_reply is None:
                    proposal_notes, proposal_to_mark = (
                        _scan_proposal_statuses(
                            node_chain, user_id, licence=licence)
                    )
                # The artifact versions the history replays (#604).
                _prefetch_replayed_versions(node_chain, user_id)
                # The versions whose text the prompt shows inline: a
                # replayed write is a diff only against one of them or a
                # version an earlier answer showed (_artifact_write_report).
                inline_shown = _pinned_inline_versions(
                    artifacts_node, user_id,
                    ("memory", "scratchpad", "intentions"))
                inline_shown |= _pinned_inline_versions(
                    ai_prefs_node, user_id, ("ai_preferences",))
                if cached_system_render is not None:
                    inline_shown |= _pinned_inline_versions(
                        system_node, user_id, tuple(_INLINE_PLACEHOLDER_OF))

            model_config = flask_app.config["SUPPORTED_MODELS"][model_id]
            provider = model_config["provider"]
            api_model = model_config["api_model"]

            if provider == "anthropic" and not api_keys["anthropic"]:
                raise ValueError("Anthropic API key is not configured.")
            elif provider == "openai" and not api_keys["openai"]:
                raise ValueError("OpenAI API key is not configured.")

            # #348: OpenAI Prompt Cache Diagnostics. The first call compares
            # itself to the last OpenAI call on this node's ancestor path,
            # each tool round to the round before.
            cache_diag = ConversationCacheDiagnostics(
                enabled=(provider == "openai"
                         and bool(model_config.get("cache_diagnostics"))),
                user_id=user_id, node_chain=node_chain)

            # Characters of the prompt the next call sends (#648): set
            # before each call, logged with its cost row, so the next turn
            # knows the thread's tokens per character (thread_size).
            prompt_size = {"chars": None}

            def _log_api_cost(resp, node):
                """Log an APICostLog row for one model call. Every model call
                costs money — the retrieval loop logs once per round.
                *node* is the LLM node the call's text was written to; the
                row points at it (request_ref) so the next turn can find its
                cache-diagnostics baseline (#348).

                Pricing and the unified column semantics (full-prompt
                input_tokens, cache read/write columns across providers,
                #187/#189/#286) live in llm_cost_log_fields; this only adds
                the per-turn cache log lines."""
                in_toks = resp.get("input_tokens", 0)
                cache_read_toks = resp.get("cache_read_input_tokens", 0)
                cache_write_toks = resp.get(
                    "cache_creation_input_tokens", 0)
                cached_input_toks = resp.get("cached_tokens", 0)
                cache_write_subset_toks = resp.get(
                    "cache_write_subset_tokens", 0)
                if cache_read_toks or cache_write_toks:
                    logger.info(
                        "Prompt cache usage: read=%d write=%d uncached=%d",
                        cache_read_toks, cache_write_toks, in_toks)
                if cached_input_toks or cache_write_subset_toks:
                    logger.info(
                        "OpenAI prompt cache: %d/%d input tokens cached, "
                        "%d written",
                        cached_input_toks, in_toks, cache_write_subset_toks)
                diag_fields = cache_diag.log_fields(resp, node.id)
                db.session.add(APICostLog(
                    user_id=user_id,
                    model_id=model_id,
                    request_type="conversation",
                    prompt_chars=prompt_size["chars"],
                    **llm_cost_log_fields(model_id, resp),
                    **diag_fields,
                ))

            def _refuse_thread_too_long(size, message=None, code=None):
                """The assembled prompt is over THREAD_PROMPT_TOKEN_LIMIT
                (#648): the reply fails with the limit's message (for
                its reason) before any generation call, and the
                measurement is recorded ($0 row) under the node it was
                asked under, so the reply form and the next request know
                it: with the prompt's characters only when the size was
                certain (a count, or the thread's own ratio), else the
                row is never a base and the next request measures again.
                The marker gives the clients the code (llm-status
                ``error_code``). *message* and *code* replace the limit's
                for a Glean refused by its model's price step (#733)."""
                from backend.utils.thread_size import (
                    THREAD_TOO_LONG_CODE, prompt_limit, record_refusal,
                    refusal_message,
                )
                code = code or THREAD_TOO_LONG_CODE
                logger.warning(
                    "Node %s: prompt ~%d tokens >= limit %d (%s, %s); "
                    "reply refused before any generation call (%s)",
                    llm_node_id, size.tokens, prompt_limit(flask_app.config),
                    size.reason, "certain" if size.certain else "estimate",
                    code)
                record_refusal(user_id, model_id, parent_node_id,
                               size.tokens,
                               size.chars if size.certain else None)
                llm_node.llm_task_status = 'failed'
                llm_node.llm_task_error = (message
                                           or refusal_message(size.reason))
                llm_node.llm_task_progress = 100
                llm_node.streaming_content = None
                update_tool_meta(llm_node, REFUSED_MARKER,
                                 {"code": code},
                                 append_if_missing=True)
                db.session.commit()
                if speech_turn is not None:
                    speech_turn.abort()
                return {
                    'parent_node_id': parent_node_id,
                    'llm_node_id': llm_node_id,
                    'status': 'refused',
                    'reason': code,
                }

            def _refuse_glean_without_room(rest):
                """A Glean's list (tweets, news articles, World risks
                items) has no room for one entry: the thread itself is
                too long, or, where the model's price step sets the
                budget and the thread limit would leave room, too long
                for a Glean on this model (#733), which the sentence says
                so as not to send the person away from a thread that
                works with another model, named as their picker names it
                (ca_feed.glean_too_long_for_model)."""
                too_long_here = glean_too_long_for_model(
                    model_id, flask_app.config, rest.tokens,
                    user=db.session.get(User, user_id))
                if too_long_here:
                    return _refuse_thread_too_long(
                        rest, message=too_long_here,
                        code=GLEAN_TOO_LONG_FOR_MODEL_CODE)
                return _refuse_thread_too_long(rest)

            def _read_on_hold():
                """The Read's owner pressed "Delete all my content" after it
                was asked for (#590), the Read's node is hidden, or the
                account is being deleted. Its picks would save tweets and
                marks the user asked to delete. A Read asked for after
                the request read only what came since, and is kept."""
                from backend.utils.hidden_rows import read_before_deletion
                # Read from the database, not the (possibly stale) object;
                # unlike a refresh this keeps the run's pending changes.
                deleted_at, asked_at = db.session.query(
                    Node.deleted_at, Node.created_at).filter(
                    Node.id == llm_node.id).one()
                return (deleted_at is not None
                        or read_before_deletion(
                            llm_node.human_owner_id or user_id, asked_at))

            def _drop_held_read(resp):
                """A Read result that arrived while the writing is on hold:
                the provider billed it, so its cost row is written (once
                per batch result, as for a reply the collect cannot use),
                and nothing else: no pick, no saved tweet, no reply text,
                no hidden reference made visible again."""
                if (not resp.get("cut_off")
                        and _claim_failed_feed_cost(llm_node, resp)):
                    _log_api_cost(resp, llm_node)
                llm_node.llm_task_status = 'failed'
                llm_node.llm_task_error = READ_ON_HOLD_TEXT
                llm_node.llm_task_progress = 100
                db.session.commit()
                logger.info("Node %s: Read result dropped, the owner's "
                            "writing is on hold for deletion", llm_node.id)
                if resp.get("batch"):
                    saved_batches.append(batch_entry)   # #667
                return {
                    'parent_node_id': parent_node_id,
                    'llm_node_id': llm_node.id,
                    'status': 'cancelled',
                    'reason': 'writing_on_hold',
                }

            def _collect_feed(resp):
                """_collect_feed_reply for this turn. A reply the collect
                cannot use (FeedReplyError: not the promised object, or cut
                off at the output limit) was still billed, so its cost row
                is written before the error fails the node: the row the
                finalize writes for a collected reply (_log_api_cost). The
                task's error handler commits it with the failure. Anything
                else that stops the collect is billed all the same, and
                its row is committed here; once per batch result in both
                cases (_claim_failed_feed_cost)."""
                try:
                    return _collect_feed_reply(llm_node, resp, ca_refs)
                except FeedReplyError:
                    if (not resp.get("cut_off")
                            and _claim_failed_feed_cost(llm_node, resp)):
                        _log_api_cost(resp, llm_node)
                    raise
                except Exception:
                    # Saving the picks failed (a database error, say). The
                    # session may be unusable until rolled back, and the
                    # error handler rolls back what a batch run leaves
                    # pending before it polls again, so the row is
                    # committed here on its own. Only this collect's own
                    # writes are pending (the picks, the render's dropped
                    # count): the render and the batch entry were
                    # committed before the call or by the poll. Rolled
                    # back first, so the claim's stamp on the entry lands
                    # in the same commit as the row: the next poll's
                    # collect, failed or finalized, then logs nothing.
                    db.session.rollback()
                    try:
                        if (not resp.get("cut_off")
                                and _claim_failed_feed_cost(llm_node, resp)):
                            _log_api_cost(resp, llm_node)
                        db.session.commit()
                    except Exception:
                        db.session.rollback()
                        logger.exception(
                            "Node %s: the cost row of a Glean whose "
                            "collect failed was not written", llm_node_id)
                    raise

            def _news_scores_by_id(scores, reasons=None):
                """{NewsItem id: (score, reason)} of the first step's list
                (the model's own short reason; no article text)."""
                if not scores:
                    return None
                reasons = reasons or {}
                return {news_refs[n]["item_id"]: (score, reasons.get(n))
                        for n, score in scores.items() if n in news_refs}

            def _news_score_step():
                """Step 1 by scoring: the day's list in batches of
                NEWS_SCORE_BATCH, each call the same prefix and its batch
                (utils/news_glean.score_articles). The spend limit is
                checked first, against the estimate of every call of the
                glean. Returns (kept list numbers, responses, scores,
                failed batch count, unscored list numbers)."""
                import math as _math
                from backend.utils.spend import user_is_capped as _capped
                instructions = news_glean.score_instructions(
                    user_id, key=(world_risks.SCORE_KEY if is_world_risks
                                  else news_glean.NEWS_SCORE_KEY))
                prefix, swapped = news_glean.score_prefix(
                    messages, news_node.get_content(), instructions,
                    news_content)
                # The prefix is the cache's: the same bytes each call,
                # its end marked for the provider.
                news_glean.mark_prefix_for_cache(prefix, provider)
                batch = news_glean.news_score_batch(flask_app.config)
                batches = _math.ceil(len(news_refs) / batch)
                # The model's lowest effort, for a model that thinks or
                # reasons first; its cap gets room for that.
                score_effort = (flask_app.config["SUPPORTED_MODELS"]
                                .get(model_id) or {}).get("lowest_effort")
                thinking = (news_glean.news_score_thinking_tokens(
                    flask_app.config) if score_effort else 0)
                per_article = news_glean.news_score_tokens_per_article(
                    flask_app.config)
                estimate = news_glean.estimate_scoring_usd(
                    model_id, approximate_token_count(_messages_text(prefix)),
                    approximate_token_count(news_content), batches,
                    len(news_refs), per_article=per_article,
                    thinking=thinking)
                budget = glean_prompt_budget(model_id, flask_app.config)
                from backend.utils.cost import calculate_llm_cost_microdollars
                estimate += calculate_llm_cost_microdollars(
                    model_id, budget or 0, 2000) / 1e6
                # Every ceiling of the account (a trial's or a free
                # period's too, not only the month's or the period's).
                if _capped(user_id) or not news_glean.scoring_fits_spend_limit(
                        User.query.get(user_id), flask_app.config, estimate):
                    raise UserMessageError(
                        "This glean would go over your AI spend limit.")
                logger.info("Node %s: news scoring, %d batches of %d, "
                            "estimated $%.4f with step 2", llm_node_id,
                            batches, batch, estimate)

                def call(msgs, seconds_left, max_tokens):
                    """One scoring call, in a worker thread, at the model's
                    lowest effort. It is never retried past the step's
                    deadline and stops at its first stream event after it;
                    a stall ends at its read timeout (at most
                    NEWS_SCORE_READ_SECONDS). Its cost row is written here,
                    in the worker's own app context and session, as soon as
                    the response arrives, also when that is after the
                    glean has moved on."""
                    deadline = time.monotonic() + seconds_left
                    with flask_app.app_context():
                        resp = LLMProvider.get_completion(
                            model_id, msgs, api_keys, tools=None,
                            prompt_cache_key=f"loore-t{thread_root_id}",
                            output_schema=news_glean.NEWS_SCORE_SCHEMA,
                            user_id=user_id, max_tokens=max_tokens,
                            request_timeout=max(1.0, min(
                                seconds_left,
                                news_glean.NEWS_SCORE_READ_SECONDS)),
                            explicit_cache=True, deadline=deadline,
                            effort=score_effort)
                        try:
                            db.session.add(APICostLog(
                                user_id=user_id, model_id=model_id,
                                request_type="conversation",
                                request_ref=f"node:{llm_node_id}",
                                **llm_cost_log_fields(model_id, resp)))
                            db.session.commit()
                        except Exception:
                            db.session.rollback()
                            logger.exception(
                                "Node %s: a news scoring call's cost row "
                                "was not written", llm_node_id)
                        finally:
                            db.session.remove()
                        return resp

                scores, responses, failed, unscored, reasons = (
                    news_glean.score_articles(
                        prefix, news_refs, call, batch,
                        deadline=news_glean.NEWS_SCORE_DEADLINE_SECONDS,
                        instructions=None if swapped else instructions,
                        per_article=per_article, thinking=thinking))
                if failed and failed >= batches:
                    raise UserMessageError(
                        ("Sentinel's items" if is_world_risks
                         else "The news")
                        + " could not be scored this time. Please try "
                        "again.")
                kept = news_glean.shortlist_from_scores(scores, news_refs)
                return kept, responses, scores, failed, unscored, reasons

            def _collect_news(resp):
                """The news glean's collect (news_glean.collect_news_reply):
                its picks saved, the reply's text rendered. A reply the
                collect cannot use was still billed: its cost row is
                written before the error fails the node, as above."""
                try:
                    return news_glean.collect_news_reply(
                        llm_node, resp, news_refs,
                        kind=(world_risks.PICK_KIND if is_world_risks
                              else news_glean.KIND_NEWS))
                except FeedReplyError:
                    if not resp.get("cut_off"):
                        _log_api_cost(resp, llm_node)
                    raise
                except Exception:
                    # Anything else that stops the collect (saving the
                    # picks failed in the database, 2026-12-03): the call
                    # was billed all the same. The session may be unusable
                    # until rolled back, and the task's error handler
                    # would lose a row left pending, so the row is
                    # committed here on its own before the error goes on.
                    db.session.rollback()
                    try:
                        _log_api_cost(resp, llm_node)
                        db.session.commit()
                    except Exception:
                        db.session.rollback()
                        logger.exception(
                            "Node %s: the cost row of a news glean whose "
                            "collect failed was not written", llm_node_id)
                    raise

            # Turn-scoped relative-quote labels: a short label ("A") maps to
            # ("node"|"external", id) — assigned when search results are
            # labeled, consumed by canonicalization wherever the model's
            # text is stored or shown (the streamed partial text too, so
            # it lives from the first call on).
            quote_labels = {}
            # The saved references this call's recent raw window names
            # ("reference N", fresh or from the cached render): read_full
            # opens them by that name, and {quote:reference N} quotes
            # them (_canonicalize_quote_labels). Kept as a set of their
            # own as well: reads during the turn add names to the map,
            # never to this set.
            window_references = frozenset(
                set(context_usage.named_references)
                | set(cached_system_references))
            for _ref_id in window_references:
                quote_labels[reference_name(_ref_id).upper()] = (
                    "external", _ref_id)
            streaming_replies = flask_app.config.get(
                "STREAMING_REPLIES", True)

            # The effort of a live call's replies, first call and
            # continuations alike (the provider's cache holds it): nothing
            # is sent anywhere else.
            own_effort = getattr(call_reply or closing_reply, "effort", None)
            call_settings = {"effort": own_effort} if own_effort else {}

            # While Microsoft's voice reads, the model marks what it
            # writes in another language (language_marks, A.260). One look
            # at the setting for the whole turn. A read's reply is JSON its
            # collect puts together: it has none. The marks are taken out
            # of what is shown whether they were asked for or not: the
            # model also sees them in the thread's texts.
            marks_told = language_marks.are_on(flask_app.config)
            marks_kept = not (needs_ca or needs_news)

            def _marks_in_order(resp):
                """*resp* as everything after the model call gets it."""
                return language_marks.of_answer(resp, keep=marks_kept)

            def _live_call(target_node, model_call, stream=True):
                """One model call writing *target_node*'s reply, shown (and
                in voice, spoken) while it streams (#367).
                ``model_call(listener)`` makes it. A call that fails after text arrived returns
                that text as a cut-off reply instead of raising: the user
                has already read or heard it."""
                speech = (speech_turn.node(target_node.id)
                          if speech_turn is not None and stream else None)
                own_stream = None
                if closing_reply is not None:
                    own_stream = closing_reply.stream(
                        target_node, lambda raw: _canonicalize_quote_labels(
                            raw, quote_labels), speech, streaming_replies,
                        tell_language=marks_told and marks_kept)
                    if own_stream is None:
                        return _marks_in_order(model_call(None))
                if speech is not None or call_reply is not None:
                    voice_timing.mark(target_node.id, "llm_request")
                if call_reply is not None:
                    call_reply.prompt_chars = prompt_size["chars"]
                if (not (stream and streaming_replies) and speech is None
                        and call_reply is None):
                    return _marks_in_order(model_call(None))
                reply = own_stream or ReplyStream(
                    target_node,
                    canonicalize=lambda raw: _canonicalize_quote_labels(
                        raw, quote_labels),
                    speech=speech,
                    show=(stream and streaming_replies
                          or call_reply is not None),
                    tell_language=marks_told and marks_kept,
                    **({"call": call_reply} if call_reply else {}))
                try:
                    if call_reply is not None:
                        response = call_reply.model_call(model_call, reply)
                    else:
                        response = model_call(reply)
                        reply.finish()
                    return _marks_in_order(response)
                except (PromptTooLongError, Retry, Reject):
                    raise
                except Exception as e:
                    if not reply.text.strip() or not _provider_failure(e):
                        raise
                    logger.warning(
                        "Reply for node %s cut off by a provider failure "
                        "after %d chars", target_node.id, len(reply.text),
                        exc_info=True)
                    if _account_failure(e):
                        # Asking again won't get the rest (#369): the
                        # note says why instead (also spoken).
                        return reply.cut_off(
                            f"\n\n*(The reply was cut off here. {e})*")
                    return reply.cut_off()

            # Circles: the entries whose text this prompt holds, whether any
            # of them is shared, and the tools used so far. The reply's
            # record (circles.written_with_line) and the last look before
            # each request (circles.request_still_allowed) read them.
            sent_node_ids = set()
            tools_used = set()
            written_with = {}
            carries_shared = [_carries_circle_text(node_chain, llm_node)]
            quotable_here = _quotable_here(llm_node.audience_root_id)

            def _asker_has(placeholder):
                """What *placeholder* filled in was there. For a stored
                render of the prompt: the version pinned on it."""
                from backend.utils.context_artifacts import (
                    PLACEHOLDER_TO_ARTIFACT)
                if (cached_system_render is None
                        or placeholder not in (_sys_text or "")):
                    return bool({
                        USER_PROFILE_PLACEHOLDER: user_profile_content,
                        USER_TODO_PLACEHOLDER: user_todo_content,
                        USER_RECENT_PLACEHOLDER: user_recent_content,
                        USER_RECENT_RAW_PLACEHOLDER: user_recent_raw_content,
                        USER_AI_PREFERENCES_PLACEHOLDER: (
                            user_ai_preferences_content),
                        USER_MEMORY_PLACEHOLDER: user_memory_content,
                        USER_SCRATCHPAD_PLACEHOLDER: user_scratchpad_content,
                        USER_INTENTIONS_PLACEHOLDER: user_intentions_content,
                        USER_ARTIFACTS_INDEX_PLACEHOLDER: (
                            user_artifacts_index),
                    }.get(placeholder, user_export_content))
                name = placeholder.strip("{}")
                kind = PLACEHOLDER_TO_ARTIFACT.get(name)
                if kind == "user_artifact" and name != "user_artifacts_index":
                    return (name.removeprefix("user_")
                            in system_node.get_user_artifacts())
                return kind is None or system_node.has_artifact(kind)

            def _note_written_with():
                """What the assembled prompt holds, for the reply's owner's
                share step. Loore's own prompts are no entry of anybody's.
                Nothing is noted while Circles is off."""
                if not pointers_may_exist():
                    return
                texts = {n.id: n.get_content() for n in node_chain
                         if _alive(n) and (_fills(n) or n.is_system_prompt)}
                written_with.update(
                    thread_only=thread_only,
                    own=_cz.own_documents(
                        [texts[n.id] for n in node_chain
                         if n.id in texts and _fills(n)], _asker_has),
                    nodes=sent_node_ids - {
                        n.id for n in node_chain
                        if n.id in texts and n.is_system_prompt
                        and _cz.default_prompt_state(n, texts[n.id])})

            def _record_written_with(target):
                if written_with:
                    _cz.record_written_with(
                        target, tools=tools_used, **written_with)

            def _check_still_allowed():
                """Right before a request that carries entries of a shared
                thread: may every one of them still go out? One taken back,
                deleted or set to None since the prompt was built stops the
                reply."""
                if carries_shared[0] and not _cz.request_still_allowed(
                        llm_node.audience_root_id, user_id, sent_node_ids):
                    logger.warning(
                        "Node %s: the thread changed before the request; "
                        "nothing sent", llm_node_id)
                    raise UserMessageError(_cz.THREAD_CHANGED)

            MAX_RETRIES = 3
            for attempt in range(MAX_RETRIES + 1):
                if needs_export:
                    user = User.query.get(user_id)
                    if user and max_export_tokens != 0:
                        # Use the timestamp of the node containing {user_export} as cutoff
                        # to only include archive data created before that node
                        created_before = (export_node.created_at
                                          if _pins(export_node) else None)
                        # days=N floors the window at N days before that
                        # same cutoff, so a period review anchors to when
                        # the request was written, not when the task runs.
                        created_after = None
                        if export_days is not None:
                            # Naive UTC to match Node.created_at columns.
                            window_end = created_before or datetime.utcnow()
                            created_after = window_end - timedelta(days=export_days)
                        chronological = export_params.get('keep') == 'oldest'
                        # Every entry, quote and reference the archive
                        # renders reports to the licence: one 'chat'
                        # entry takes the turn to chat keys (#326).
                        user_export_content = build_user_export_content(
                            user,
                            max_tokens=max_export_tokens,
                            filter_ai_usage=True,
                            created_before=created_before,
                            created_after=created_after,
                            chronological_order=chronological,
                            include_strategy="engaged_threads",
                            licence=licence,
                            # Markers in other people's text stay held
                            # through the quote passes below.
                            hold_others_markers=True,
                        )
                        requested_max = export_params.get('max_export_tokens')
                        logger.info(
                            f"Built user export for {user_id}: "
                            f"{len(user_export_content or '')} chars, "
                            f"~{approximate_token_count(user_export_content or '')} tokens, "
                            f"cutoff={created_before}, "
                            f"created_after={created_after}, "
                            f"strategy=engaged_threads, "
                            f"requested_max={requested_max} "
                            f"(attempt {attempt + 1})"
                        )

                # Track which heavy-context placeholders have been replaced
                # so subsequent occurrences get emptied (dedup).
                # user_todo and user_ai_preferences are NOT deduped — a
                # re-injected placeholder repeats the same pinned snapshot
                # (since #191 all artifacts resolve to the version recorded
                # on the node, not a re-fetched "latest").
                replaced_profile = False
                replaced_recent = False
                replaced_recent_raw = False
                # #139: the archive goes in at its first occurrence only,
                # every later one reads as a stub; likewise the day's
                # tweets on the read prompt.
                export_fill = FirstThen(user_export_content,
                                        "(see archive above)")
                ca_fill = FirstThen(ca_tweets_content or "", CA_TWEETS_STUB)
                news_fill = FirstThen(news_content or "",
                                      news_glean.NEWS_STUB)
                guidance_values = _guidance_values(user_id)

                # Temporal grounding (#130): every message is prefixed with an
                # absolute local-time stamp derived from the node's updated_at
                # (falling back to created_at), rendered in the conversation
                # owner's timezone. The model infers "now" from the most recent
                # message's stamp — no separate "Today is X" anchor, no
                # relative phrasing.
                _owner = User.query.get(user_id)
                user_tz = (_owner.timezone if _owner and _owner.timezone
                           else "UTC")

                messages = []
                sent_node_ids.clear()
                # The index of each chain node's first message: what was
                # written since the thread's last measured prompt is
                # measured from there (#648, thread_size).
                msg_start = {}
                system_msg_index = None
                last_assistant_index = None
                latest_user_msg_index = None
                # References the assistant quoted in earlier turns, in
                # order — collected here where the content is already
                # decrypted (no second KMS pass), noted after the loop.
                quoted_ext_ids = []
                # The references the person quoted in their own messages
                # of this thread.
                persons_ext_ids = set()
                # How the note names a read reply's picks (author and
                # text, no number; ca_feed.pick_label), by item id.
                pick_labels = {}
                # The read replies rendered for the model: the user's
                # verdicts on their intros go in the note too (#502).
                rendered_read_ids = []
                # Version numbers of the artifact versions the replayed
                # writes show, counted once per prompt, and the versions
                # whose text the prompt has shown so far (#604).
                replay_numbers = {}
                replay_known = set(inline_shown)
                # A live call's note stands in front of the call's first
                # entry, on every turn the same bytes at the same place.
                call_from = (call_reply.first_entry(node_chain)
                             if call_reply is not None else None)
                for node in node_chain:
                    msg_start[node.id] = len(messages)
                    if call_from is not None and node.id == call_from:
                        messages.append(call_reply.note(user_tz))
                    if node.id in below_taken_back:
                        messages.append({
                            "role": "user",
                            "content": [{"type": "text",
                                         "text": TAKEN_BACK_NOTICE}],
                        })
                    author = node.user.username if node.user else "Unknown"
                    if thread_only and is_opening(node):
                        author = "Loore"
                    is_llm_node = node.node_type == "llm" or (node.llm_model is not None)
                    time_prefix = local_stamp(node.updated_at or node.created_at, user_tz)

                    # #192: reuse the cached system-prompt render verbatim.
                    if (node is system_node
                            and cached_system_render is not None):
                        system_msg_index = len(messages)
                        sent_node_ids.add(node.id)
                        messages.append({
                            "role": "user",
                            "content": [{"type": "text",
                                         "text": cached_system_render}],
                        })
                        continue

                    # Soft-deleted ancestor: scrub content so the AI doesn't
                    # ingest deleted user data. We still include the node so
                    # the conversation structure is preserved (better than
                    # an unexplained gap, which tends to make models try to
                    # "fill in" what's missing). An ancestor hidden with its
                    # owner's deleted account (#269) is scrubbed the same
                    # way, as it will be after the purge.
                    if _gone(node):
                        message_text = (
                            f"{time_prefix} "
                            "[Earlier message in this thread was deleted "
                            "by the author]"
                        )
                        role = "assistant" if is_llm_node else "user"
                        # Text blocks, like every other message: the
                        # payload log below and the providers read them.
                        messages.append({
                            "role": role,
                            "content": [{"type": "text",
                                         "text": message_text}],
                        })
                        continue

                    # With its language marks: byte for byte the same on
                    # every turn (the cached prefix).
                    node_content = node.get_content_for_model()
                    sent_node_ids.add(node.id)
                    # This reply's update_artifact calls, replayed after its
                    # text as tool calls with the system's answers (#604).
                    replayed_writes = []

                    # Circles: an AI reply another member of the shared
                    # thread asked for is not this model's own earlier
                    # turn. It is sent as a message in the thread, named
                    # like a person's entry ("<model> via @<requester>:"),
                    # so each model can tell the replies apart. The
                    # requester's own replies stay assistant turns, and
                    # outside shared threads nothing changes.
                    others_reply_label = (
                        _others_circle_reply_label(node, user_id)
                        if is_llm_node else None)
                    if is_llm_node:
                        role = "assistant"
                        # A reply a live call broke off: where the person
                        # began to speak (never stored in the text). Only
                        # in their own replies: "they" in the line is the
                        # person whom the model answers. (People who read a
                        # public answer see the place, with the name:
                        # utils/interrupted.)
                        if node_is_users(node, user_id):
                            node_content = with_heard_line(
                                node_content, node.heard_chars,
                                stopped=(node.heard_chars is not None
                                         and was_stopped(node)))
                        message_text = f"{time_prefix} {node_content}"
                        if others_reply_label:
                            role = "user"
                            message_text = (
                                f"{time_prefix} {others_reply_label}: "
                                f"{node_content}")
                        # Saved references resolve against the requester:
                        # only in their own replies. Another person's
                        # reply (a member's in a circle-shared thread
                        # among them) keeps its markers as written and
                        # names none of the requester's marks.
                        if has_ext_quotes(node_content) and not thread_only and (
                                node_is_users(node, user_id)):
                            quoted_ext_ids.extend(
                                find_ext_quote_ids(node_content))
                            if node.id in ca_reply_ids:
                                # A read reply quotes tweets the model
                                # never wrote out (it cited numbers; the
                                # markers were filled in on collect), so
                                # give it the tweets back, by author and
                                # text and with no number: the numbers
                                # it picked by belonged to that read's
                                # list, and a row id read as one collides
                                # with today's (Glean again after the
                                # archive refreshed, 2026-10-13). Marks
                                # stay out of this rendering — it is
                                # re-sent on every later turn and must
                                # not change under the user's hand; they
                                # travel in the note at the end of the
                                # prompt, naming each pick the same way.
                                message_text, picked, labels = (
                                    render_read_reply_for_model(
                                        message_text, user_id))
                                pick_labels.update(labels)
                                rendered_read_ids.append(node.id)
                                licence.note_external(picked)
                            elif node.id in news_reply_ids:
                                # A news glean's reply: its picks come back
                                # as the articles, by outlet and title, no
                                # number (news_glean).
                                message_text, picked, labels = (
                                    news_glean.render_news_reply_for_model(
                                        message_text, user_id))
                                pick_labels.update(labels)
                                rendered_read_ids.append(node.id)
                                licence.note_external(picked)
                        # Tag proposals with node ID for tracking
                        if is_agentic and node.tool_calls_meta:
                            try:
                                tcm = json.loads(node.tool_calls_meta)
                                for index, entry in enumerate(tcm):
                                    ename = entry.get("name")
                                    if ename == "propose_todo":
                                        message_text += (
                                            f"\n\n[todo-proposal:"
                                            f"{node.id}]"
                                        )
                                    elif ename == "propose_github_issue":
                                        message_text += (
                                            f"\n\n[issue-proposal:"
                                            f"{node.id}]"
                                        )
                                    elif ename == "propose_feedback":
                                        message_text += (
                                            f"\n\n[feedback-proposal:"
                                            f"{node.id}]"
                                        )
                                    elif ename == "propose_share":
                                        message_text += (
                                            f"\n\n[share-proposal:"
                                            f"{node.id}]"
                                        )
                                    elif (ename == "update_artifact"
                                          and not in_others_thread
                                          and (node.human_owner_id
                                               or node.user_id) == user_id):
                                        # The user's own replies only: on
                                        # another user's reply the write
                                        # and its artifact are theirs. The
                                        # proposal tags above stay, as the
                                        # proposals are in the reply's text.
                                        # Durable record of the write: the
                                        # within-turn result round is
                                        # injected only into that turn's
                                        # in-flight messages. Replayed
                                        # with its version and diff, a
                                        # later edit can quote what the
                                        # write changed (#604).
                                        replayed_writes.append(
                                            (index, entry))
                            except (json.JSONDecodeError, TypeError):
                                pass
                    else:
                        role = "user"
                        message_text = (
                            f"{time_prefix} author {author}: {node_content}"
                        )
                        # Someone else's node (their system prompt in a
                        # public thread, a message of theirs): its personal
                        # placeholders read as empty, and none of the
                        # resolvers below run on it.
                        owned = _fills(node)
                        if not owned:
                            message_text = blank_personal_placeholders(
                                message_text)
                        # Every placeholder in the message is filled in ONE
                        # pass (fill_placeholders): text filled in for one
                        # (the archive, the day's tweets, the recent raw
                        # window, a memory entry that names
                        # {user_intentions}) is never searched for the
                        # others (#518). render_system_message fills the
                        # system prompt the same way, byte for byte (#187
                        # cache prefix).
                        values = {}
                        patterns = []
                        # {user_export}: the first occurrence gets the
                        # archive, repeats get a stub (#139): the export is
                        # the heaviest placeholder and duplicating it
                        # doubles prompt cost.
                        if (owned and user_export_content
                                and export_placeholder_match):
                            values[export_placeholder_match] = export_fill
                        # {ca_tweets}: on a read, the newest prompt's first
                        # occurrence gets the day's corpus and its repeats
                        # a stub. Every other occurrence (an older read
                        # prompt whose day went to the reply below it, or
                        # any prompt on a chat turn, see _ca_turn) reads
                        # as the chat stub.
                        if ca_node is not None:
                            if needs_ca and node is ca_node:
                                patterns.append((
                                    CA_TWEETS_PATTERN,
                                    lambda found: (
                                        ca_fill(found)
                                        if found == ca_placeholder_match
                                        else CA_TWEETS_STUB)))
                            else:
                                patterns.append((
                                    CA_TWEETS_PATTERN,
                                    lambda _found: CA_TWEETS_CHAT_STUB))
                        # {news_items}: the same, for the news glean.
                        if news_node is not None:
                            if needs_news and node is news_node:
                                patterns.append((
                                    news_glean.NEWS_ITEMS_PATTERN,
                                    lambda found: (
                                        news_fill(found)
                                        if found == news_placeholder_match
                                        else news_glean.NEWS_STUB)))
                            else:
                                patterns.append((
                                    news_glean.NEWS_ITEMS_PATTERN,
                                    lambda _found: news_glean.NEWS_CHAT_STUB))
                        if owned:
                            # Profile, recent summary and raw window: the
                            # first message carrying one gets the content,
                            # later ones a stub (dedup). The others repeat
                            # the same pinned snapshot in every message.
                            values.update({
                                USER_PROFILE_PLACEHOLDER: (
                                    "(see profile above)" if replaced_profile
                                    else user_profile_content or ""),
                                USER_TODO_PLACEHOLDER: user_todo_content or "",
                                USER_RECENT_PLACEHOLDER: (
                                    "(see recent context above)"
                                    if replaced_recent
                                    else user_recent_content or ""),
                                USER_RECENT_RAW_PLACEHOLDER: (
                                    "(see recent raw data above)"
                                    if replaced_recent_raw
                                    else user_recent_raw_content or ""),
                                USER_AI_PREFERENCES_PLACEHOLDER: (
                                    user_ai_preferences_content or ""),
                                USER_MEMORY_PLACEHOLDER: (
                                    user_memory_content or ""),
                                USER_SCRATCHPAD_PLACEHOLDER: (
                                    user_scratchpad_content or ""),
                                USER_INTENTIONS_PLACEHOLDER: (
                                    user_intentions_content or ""),
                                USER_ARTIFACTS_INDEX_PLACEHOLDER: (
                                    user_artifacts_index or "(none)"),
                            })
                            # As render_system_message (the same bytes).
                            values = _hold_document_markers(values, user_id)
                            # References the person quoted in their own
                            # entries of this thread (_reference_marks_note).
                            persons_ext_ids.update(
                                find_ext_quote_ids(node_content))
                        # {share_guidance} / {external_content_guidance}:
                        # flag-conditional, as in render_system_message.
                        values.update(guidance_values)
                        filled = set()
                        message_text = fill_placeholders(
                            message_text, values, patterns, seen=filled)
                        replaced_profile = (
                            replaced_profile
                            or USER_PROFILE_PLACEHOLDER in filled)
                        replaced_recent = (
                            replaced_recent
                            or USER_RECENT_PLACEHOLDER in filled)
                        replaced_recent_raw = (
                            replaced_recent_raw
                            or USER_RECENT_RAW_PLACEHOLDER in filled)
                        # Resolve {quote:ID} placeholders if present
                        # In text another person wrote (a public thread,
                        # or a circle-shared one), a quote resolves only
                        # when every reader of that text can read the
                        # quoted node; a saved reference (the requester's
                        # own) never does. In the requester's own nodes,
                        # as before, except inside text of someone else's
                        # they quote: there, at every depth, the same rule
                        # (quotes_inside).
                        others_text = (thread_only or
                                       not node_is_users(node, user_id))
                        resolved_ids, ext_ids = [], []
                        if needs_quotes and has_quotes(message_text):
                            message_text, resolved_ids = resolve_quotes(
                                message_text, user_id, for_llm=True,
                                tz_name=user_tz,
                                only=(quotable_here if thread_only
                                      else _quotable_for_thread(node)
                                      if others_text else None),
                                inside=((lambda _id: quotable_here)
                                        if thread_only else quotes_inside(
                                            user_id, _quotable_for_thread)),
                                # A quoted AI reply's saved-reference
                                # markers, in an account set to None.
                                keep_ext=reference_markers_kept(user_id))
                            if resolved_ids:
                                logger.info(f"Resolved quotes for node IDs: {resolved_ids}")
                                licence.note_nodes(resolved_ids)
                                sent_node_ids.update(resolved_ids)
                                if others_circle_writing_ids(
                                        resolved_ids, user_id):
                                    carries_shared[0] = True
                        # Resolve {quote_ext:ID} (saved references) inline —
                        # small, non-recursive, owner-only. One held in
                        # quoted text someone else wrote stays as written.
                        if has_ext_quotes(message_text) and (
                                not others_text):
                            message_text, ext_ids = resolve_ext_quotes(
                                message_text, user_id, for_llm=True)
                            licence.note_external(ext_ids)
                        if node is system_node:
                            _note_in_render(context_usage, _sys_text,
                                            resolved_ids, ext_ids)
                        message_text = release_quotes(message_text)

                    if (node.id == parent_node_id and not is_llm_node
                            and cache_split_offset
                            and node.deleted_at is None):
                        # #187: two-block transcript split. Block A is the
                        # prefix the finalize pre-warm already cached
                        # (byte-identical incl. the recording-start stamp);
                        # block B is the final transcribed batch.
                        head_len = len(message_text) - len(node_content) \
                            + cache_split_offset
                        if 0 < head_len < len(message_text):
                            latest_user_msg_index = len(messages)
                            messages.append({
                                "role": role,
                                "content": [
                                    {"type": "text",
                                     "text": message_text[:head_len]},
                                    {"type": "text",
                                     "text": message_text[head_len:]},
                                ],
                            })
                            continue

                    if node.id == parent_node_id and not is_llm_node:
                        latest_user_msg_index = len(messages)
                    if node is system_node:
                        system_msg_index = len(messages)
                        # Same bytes render_system_message gives the warm.
                        message_text = system_block_text(message_text)
                        if (system_render_cacheable
                                and cached_system_render is None
                                and attempt == 0):
                            # Someone else's prompt renders none of the
                            # user's rows (placeholders blanked), so its
                            # render carries no verdict of theirs.
                            _verdict_text = (
                                _sys_text if _fills(system_node) else "")
                            store_render(
                                flask_app.config, system_node, message_text,
                                render_variant,
                                unlicensed=context_usage.reason(_verdict_text),
                                rows=context_usage.rows(_verdict_text),
                                references=(
                                    context_usage.named_references
                                    if USER_RECENT_RAW_PLACEHOLDER
                                    in _verdict_text else ()),
                                inputs=context_usage.inputs(_verdict_text),
                                user_id=user_id)
                    if role == "assistant":
                        last_assistant_index = len(messages)
                    messages.append({
                        "role": role,
                        "content": [{"type": "text", "text": message_text}]
                    })
                    if replayed_writes:
                        # The reply's artifact writes on the tool channel:
                        # its calls after its text, then the system's
                        # answers in a user message of their own (#604).
                        calls, answers = _replayed_write_blocks(
                            node, replayed_writes, user_id,
                            licence=licence, numbers=replay_numbers,
                            known=replay_known)
                        messages[-1]["content"].extend(calls)
                        messages.append({"role": "user", "content": answers})
                # Where the nodes' messages end and the notes begin (#648).
                nodes_end = len(messages)

                # Inject agentic context notes as a final user message
                agentic_notes = (
                    proposal_notes
                    + ([pending_draft_note] if pending_draft_note else [])
                )
                # Inject mode indicator only when the mode changes
                # (or on the first turn to establish the initial mode). A
                # live call has its own note (above), and its closing turn
                # one too (below).
                if (is_agentic and source_mode
                        and call_reply is None and closing_reply is None):
                    prev_mode = _get_previous_source_mode(
                        node_chain, user_id)
                    if prev_mode != source_mode:
                        mode_labels = {
                            'voice': (
                                "[Mode: Voice. The user is speaking "
                                "and hears your response via TTS. "
                                "Keep responses concise and natural "
                                "for listening.]"
                            ),
                            'textmode': (
                                "[Mode: Text. The user is typing and "
                                "reads your response. Use formatting "
                                "(markdown, lists, headers) freely.]"
                            ),
                        }
                        mode_note = mode_labels.get(source_mode)
                        if mode_note:
                            agentic_notes.append(mode_note)
                # Semantic archive retrieval is now a within-turn loop tool
                # (`semantic_search`, see RETRIEVAL_TOOLS) the model calls when
                # it judges the archive is relevant — replacing the old
                # always-on proactive notes-channel injection (#155 → #196
                # loop). Nothing to inject here.

                # The user's read marks / verdicts on references quoted
                # earlier in the thread (see _reference_marks_note), and
                # the read thread's turn note: on a read-again the request
                # itself, on a chat turn the reminder that the read prompt
                # above still asks for a verdict and picks while this turn
                # answers the user's message. A read turn is never agentic
                # (its agentic prompts were stripped above), so these
                # close the prompt in their own user turn; a chat turn may
                # be (a Text-mode conversation under the read reply,
                # #323), and then they ride with the agentic notes.
                marked_ids = quoted_ext_ids
                if reference_markers_kept(user_id) is not None:
                    # An account set to None: the note names a reference
                    # (its author, the person's marks) only where the
                    # person quoted it themselves, in a message of this
                    # thread or an entry the window names.
                    marked_ids = [
                        i for i in quoted_ext_ids
                        if i in persons_ext_ids or i in window_references]
                reference_marks = _reference_marks_note(
                    marked_ids, user_id, labels=pick_labels,
                    intro_verdicts=_intro_verdicts(rendered_read_ids,
                                                   user_id))
                ca_note = None
                if ca_turn == "read_again":
                    # Reading on in a window the thread has read from
                    # (#717): the list holds the next older tweets, and no
                    # earlier pick is in it.
                    ca_note = (CA_READ_OLDER_TURN if ca_gleaned
                               else CA_READ_AGAIN_TURN)
                elif ca_turn == "chat":
                    ca_note = CA_CHAT_TURN_NOTE
                # The news glean's turn note, the same way.
                news_note = None
                if needs_news and news_turn == "read_again":
                    news_note = (world_risks.READ_AGAIN_TURN if is_world_risks
                                 else news_glean.NEWS_READ_AGAIN_TURN)
                elif news_turn == "chat" and not needs_ca:
                    news_note = (world_risks.CHAT_TURN_NOTE if is_world_risks
                                 else news_glean.NEWS_CHAT_TURN_NOTE)
                plain_notes = []
                notes = agentic_notes if is_agentic else plain_notes
                circle_note = _circle_thread_note(
                    llm_node, node_chain, user_id, model_id,
                    with_profile=bool(circle_prompts))
                if circle_note:
                    notes.append(circle_note)
                if (is_agentic and errands_offered(flask_app.config, user_id)
                        and (_cz.among_others(llm_node, user_id)
                             or others_circle_writing_ids(
                                 sent_node_ids.union(cached_system_nodes),
                                 user_id))):
                    from backend.utils.errands import NOT_AMONG_OTHERS
                    notes.append(NOT_AMONG_OTHERS)
                if thread_only:
                    notes.append(ONLY_THIS_THREAD_NOTE)
                if reference_marks:
                    notes.append(reference_marks)
                if ca_note:
                    notes.append(ca_note)
                if news_note:
                    notes.append(news_note)
                if is_agentic and in_others_thread:
                    notes.append(OTHERS_THREAD_NOTE)
                if call_reply is not None and call_reply.silent:
                    notes.append(SILENCE_LINE)
                if is_agentic and not in_others_thread:
                    # A session that goes on from the person's year
                    # (YEAR_V1): the year as their page shows it now, and
                    # what the session is for. With the turn's notes, made
                    # at every turn, so a quote is gone from here as soon
                    # as its entry is. The licence hears of the entries it
                    # quotes and of the year itself (with the person's
                    # corrections and the question) before the key is
                    # chosen below.
                    from backend.utils.year_page import session_note
                    year_note = session_note(
                        User.query.get(user_id),
                        node_chain[0] if node_chain else None)
                    if year_note:
                        licence.note_usage(year_note.row.ai_usage,
                                           "the year", row=year_note.row)
                        licence.note_nodes(year_note.node_ids,
                                           what="entry in the year")
                        notes.append(year_note.text)
                if promised and is_agentic and not in_others_thread:
                    notes.append(PROMISED_LINE)
                if marks_told and marks_kept:
                    # On every turn, whatever the session's prompt says.
                    notes.append(f"[{language_marks.NOTE}]")
                if (toolless_session and source_mode in TOOLLESS_MODE_NOTES
                        and closing_reply is None):
                    notes.append(TOOLLESS_MODE_NOTES[source_mode])
                limit_note = None
                if toolless_session:
                    # The first reflection before the free period starts
                    # (#849): how many of the person's turns are left, and
                    # on the last one, to close it. In the turn's notes,
                    # after every cached part of the prompt.
                    # A live conversation is one turn, however many answers
                    # it has: only the last one is told so.
                    from backend.utils.reflection_live import note_for
                    limit_note = (_first_reflection_note(
                        llm_node.human_owner_id or user_id, parent_node_id)
                        if call_reply is None else note_for(call_reply.then))
                if closing_reply is not None:
                    # The last reply before the start has to say what opens
                    # then: it is never left out.
                    from backend.utils.free_period import LIMIT_NOTE_LAST
                    notes.append(end_note(
                        bool(agentic_tools),
                        silent=limit_note != LIMIT_NOTE_LAST))
                if limit_note:
                    notes.append(limit_note)

                if is_agentic and agentic_notes:
                    # Synthetic system-side note injected after the latest real
                    # message; stamp it with "now" so the model's most-recent
                    # time anchor stays consistent with the rest of the thread.
                    now_prefix = local_stamp(
                        datetime.now(timezone.utc), user_tz
                    )
                    injected_text = f"{now_prefix} " + "\n".join(agentic_notes)
                    logger.debug(f"Agentic context injection for node {llm_node_id}: {injected_text}")
                    messages.append({
                        "role": "user",
                        "content": [{"type": "text", "text": injected_text}]
                    })
                elif plain_notes:
                    now_prefix = local_stamp(
                        datetime.now(timezone.utc), user_tz
                    )
                    messages.append({
                        "role": "user",
                        "content": [{"type": "text",
                                     "text": f"{now_prefix} "
                                             + "\n".join(plain_notes)}]
                    })

                # #222: the chain ends on parent_node, so when the reply
                # target is itself an LLM node (reply under an AI message,
                # regenerate, voice chaining) the last message is an
                # assistant turn. Anthropic models without prefill
                # support reject that outright ("conversation must end
                # with a user message"); on the others it silently
                # becomes a prefill continuation. Close every prompt
                # with a neutral user turn instead — a no-op for prompts
                # that already end on one (agentic notes, tool results).
                if messages and messages[-1].get("role") == "assistant":
                    messages.append({
                        "role": "user",
                        "content": [{"type": "text", "text": "[continue]"}]
                    })

                # #187: provider-side prompt caching (Anthropic). Mark
                # cache breakpoints: one on the rendered system prompt
                # (the big stable prefix) and one on the last assistant
                # reply (caches the whole prior conversation). Everything
                # after the last breakpoint — the new user message and the
                # volatile notes — prefills fresh each turn. Byte-identity
                # of the prefix across turns is guaranteed by #191/#192.
                if provider == "anthropic" and (is_agentic
                                                or toolless_session):
                    for idx in (system_msg_index, last_assistant_index,
                                latest_user_msg_index):
                        if idx is None:
                            continue
                        blocks = messages[idx].get("content")
                        if isinstance(blocks, list) and blocks:
                            blocks[-1]["cache_control"] = {
                                "type": "ephemeral"}

                # #717: a read keeps the newest of its window's tweets that
                # fit the prompt (_fit_read_list), so a day larger than the
                # prompt may hold is read in parts instead of refused. On
                # every assembly (a later one, after an archive was cut,
                # finds the list fitting as it is); the list's numbering
                # is pinned for the collect in the commit below, before
                # any call.
                if ca_fit_render:
                    fit = _fit_read_list(
                        messages, ca_tweets_content, ca_stats, ca_refs,
                        model_id, flask_app.config,
                        estimate=lambda msgs: assembled_prompt_size(
                            list(reversed(node_chain)), user_id, model_id,
                            msgs, msg_start, nodes_end, tools=agentic_tools,
                            reads=ca_reply_ids, whole=True))
                    if fit.text is None:
                        # The rest of the prompt leaves no room for even
                        # one tweet (_refuse_glean_without_room).
                        return _refuse_glean_without_room(fit.rest)
                    if fit.text is not ca_tweets_content:
                        logger.info(
                            "Node %s: read the newest %d of %d tweets to "
                            "fit the prompt (%s tokens counted)",
                            llm_node_id, len(fit.refs), len(ca_refs),
                            fit.counted if fit.counted is not None
                            else "not")
                    ca_tweets_content, ca_stats, ca_refs = (
                        fit.text, fit.stats, fit.refs)
                    ca_counted = fit.counted
                    record_feed_render(llm_node, ca_stats, ca_refs,
                                       days=ca_days, scope=ca_scope)
                # The news glean's list, fitted the same way (newest
                # articles first) and pinned for the collect (NewsRender).
                if news_fit_render:
                    fit = _fit_read_list(
                        messages, news_content, news_stats, news_refs,
                        model_id, flask_app.config,
                        estimate=lambda msgs: assembled_prompt_size(
                            list(reversed(node_chain)), user_id, model_id,
                            msgs, msg_start, nodes_end, tools=agentic_tools,
                            reads=ca_reply_ids | news_reply_ids, whole=True),
                        fit=news_glean.newest_news_that_fit,
                        prior="threads")
                    if fit.text is None:
                        return _refuse_glean_without_room(fit.rest)
                    if fit.text is not news_content:
                        logger.info(
                            "Node %s: listed the newest %d of %d news "
                            "articles to fit the prompt", llm_node_id,
                            len(fit.refs), len(news_refs))
                    news_content, news_stats, news_refs = (
                        fit.text, fit.stats, fit.refs)
                    ca_counted = fit.counted
                    news_glean.record_news_render(
                        llm_node, news_stats, news_refs, days=news_days,
                        source=news_source)

                # Step 3: Call LLM API
                self.update_state(state='PROGRESS', meta={'progress': 40, 'status': 'Generating response'})
                llm_node.llm_task_progress = 40
                _note_written_with()
                _record_written_with(llm_node)
                db.session.commit()
                _check_still_allowed()

                # The assembled payload may hold what the chain's verdict
                # never saw (a quoted 'chat' node, a saved reference); the
                # licence has the last word on the key (#325).
                if licence.key_type != key_type:
                    key_type = licence.key_type
                    api_keys = get_api_keys_for_usage(
                        flask_app.config, key_type)

                # Log total context being sent
                total_content = _messages_text(messages)
                estimated_tokens = approximate_token_count(total_content)
                logger.info(f"Calling LLM API: model_id={model_id}, api_model={api_model}, provider={provider}, key_type={key_type}, estimated_tokens={estimated_tokens}, total_chars={len(total_content)}")

                # #648: the assembled prompt's size, before the first call
                # (thread_size.assembled_prompt_size: the prompt's
                # characters, the base's part as it is now, at the
                # thread's measured tokens per character; a Read turn's
                # whole prompt, its tweets at the tweets prior). At or over
                # THREAD_PROMPT_TOKEN_LIMIT, an estimate that is not certain
                # is counted first (free, no billed call), so a prompt
                # under the limit is never refused or cut on a guess. Over
                # it, an archive ({user_export}), the one part that can
                # shrink, is fitted, as it is fitted to the model's window
                # below; anything else is refused here, no generation
                # call. Nothing here changes what is sent under the limit.
                # Tool rounds are not measured: a reply that started under
                # the limit finishes. A batch already submitted is
                # collected, never refused.
                thread_limit = prompt_limit(flask_app.config)
                size = assembled_prompt_size(
                    list(reversed(node_chain)), user_id, model_id, messages,
                    msg_start, nodes_end, tools=agentic_tools,
                    reads=ca_reply_ids | news_reply_ids,
                    whole=needs_ca or needs_news,
                    dense_chars=(len(ca_tweets_content)
                                 if needs_ca and ca_tweets_content
                                 and ca_tweets_content != CA_TWEETS_STUB
                                 else 0))
                prompt_size["chars"] = size.chars
                if ca_counted is not None:
                    # A read whose list was fitted by a count on this
                    # machine (#717): that count is the size.
                    size = size._replace(tokens=ca_counted, certain=True)
                if (batch_resp is None and thread_limit
                        and size.tokens >= thread_limit
                        and not size.certain):
                    counted = _counted_prompt_tokens(
                        model_id, messages, agentic_tools, api_keys, size)
                    if counted is not None:
                        size = size._replace(tokens=counted, certain=True)
                if (batch_resp is None and thread_limit
                        and size.tokens >= thread_limit):
                    fitted = (
                        _export_budget_for_limit(
                            user_export_content, size.tokens, size.chars,
                            thread_limit, flask_app.config)
                        if (needs_export and user_export_content
                            and max_export_tokens != 0
                            and attempt < MAX_RETRIES) else None)
                    if fitted:
                        max_export_tokens = fitted
                        logger.warning(
                            "Prompt ~%d tokens >= thread limit %d; "
                            "rebuilding with max_export_tokens=%d "
                            "(attempt %d/%d)", size.tokens, thread_limit,
                            max_export_tokens, attempt + 2, MAX_RETRIES + 1)
                        continue
                    return _refuse_thread_too_long(size)

                # #189: stable per-thread key improves OpenAI's
                # automatic prefix-cache routing.
                thread_root_id = (node_chain[0].id if node_chain
                                  else parent_node_id)
                # {ca_tweets}: up to ~250k tokens with the feed's
                # structured output. Only a read an admin asked to batch
                # (READ_BATCH_MARKER: /read/start, a batch rerun) goes
                # through the provider's Batch API, whose round-trip runs
                # below, after _finalize is defined; every other read, a
                # glean above all (#435: the user is waiting), and the
                # admin's live rerun (ca_live) ask the live API for the
                # same structured shape. Any provider the feed does not
                # support fails here rather than silently running the
                # unstructured call.
                if needs_ca and provider not in CA_BATCH_PROVIDERS:
                    raise UserMessageError(
                        f"{{ca_tweets}} is not supported on {model_id} "
                        f"({provider}); pick an Anthropic or OpenAI "
                        "model.")
                if needs_news and provider not in CA_BATCH_PROVIDERS:
                    raise UserMessageError(
                        f"This glean is not supported on {model_id} "
                        f"({provider}); pick an Anthropic or OpenAI model.")
                if (needs_news and (news_steps == 2 or is_world_risks)
                        and not news_step_one_done):
                    # Step 1 of a two-step news glean, on the reply's own
                    # model, over the list as fitted above (titles and
                    # descriptions): every article scored in batches
                    # (NEWS_GLEAN_STEP1 = "score"), or one call that
                    # shortlists ("shortlist"). Each call is a cost row of
                    # the reply.
                    news_step_one_done = True
                    # World risks always scores its first step.
                    news_step1 = ("score" if is_world_risks else
                                  news_glean.news_glean_step1(flask_app.config))
                    news_scores, news_unscored, news_failed = None, [], 0
                    news_reasons = {}
                    if news_step1 == "score":
                        (news_kept, step_ones, news_scores, news_failed,
                         news_unscored, news_reasons) = _news_score_step()
                    else:
                        step_one = LLMProvider.get_completion(
                            model_id,
                            news_glean.shortlist_messages(
                                messages, news_node.get_content(),
                                news_glean.shortlist_instructions(user_id)),
                            api_keys, tools=None,
                            prompt_cache_key=f"loore-t{thread_root_id}",
                            output_schema=news_glean.NEWS_SHORTLIST_SCHEMA,
                            user_id=user_id)
                        try:
                            news_kept = news_glean.parse_shortlist(
                                step_one, news_refs)
                        except FeedReplyError:
                            if not step_one.get("cut_off"):
                                _log_api_cost(step_one, llm_node)
                            raise
                        step_ones = [step_one]
                    logger.info(
                        "Node %s: news step 1 (%s) kept %d of %d (%d batches "
                        "failed)", llm_node_id, news_step1, len(news_kept),
                        len(news_refs), news_failed)
                    news_stats = dict(news_stats, failed_batches=news_failed)
                    # By NewsItem id, while news_refs is still step 1's list.
                    news_scores_by_id = _news_scores_by_id(
                        news_scores, news_reasons)
                    if not news_kept:
                        # Nothing kept: the reply is the verdict alone, no
                        # second call. The finalize logs the last call's
                        # cost, this the others'.
                        verdict = (world_risks.NOTHING_TODAY
                                   if is_world_risks else None)
                        if news_step1 == "score":
                            # Each scoring call wrote its own cost row: the
                            # verdict alone costs nothing more.
                            last = news_glean.nothing_today(
                                step_ones[-1], cost_logged=True,
                                verdict=verdict)
                        else:
                            last = news_glean.nothing_today(step_ones[-1])
                        if _read_on_hold():
                            return _drop_held_read(last)
                        news_glean.record_news_render(
                            llm_node, dict(news_stats, shortlist_count=0),
                            news_refs, days=news_days, steps=2,
                            step1=news_step1, scores=news_scores_by_id,
                            listed_external_ids=news_glean.shown_by_first_step(
                                news_refs, (), news_unscored),
                            source=news_source)
                        response = _collect_news(last)
                        batch_mode = False  # read after the loop
                        break
                    if news_step1 != "score":
                        for resp_one in step_ones:
                            _log_api_cost(resp_one, llm_node)
                    db.session.commit()
                    # Step 2: the kept articles with each one's text when it
                    # could be read, in place of the day's list, fitted by
                    # cutting the texts evenly before leaving any article
                    # out (the lowest-scored first). What step 1 judged
                    # and did not keep is recorded as shown, with what step
                    # 2 sends; an article cut for the budget, or of a
                    # failed batch, stays listable for the next glean.
                    listed_ids = news_glean.shown_by_first_step(
                        news_refs, news_kept, news_unscored)
                    two_text, two_stats, two_refs = (
                        news_glean.second_step_list(
                            news_refs, news_kept, news_stats,
                            scores=news_scores,
                            read_pages=not is_world_risks))
                    if not news_glean.replace_list(
                            messages, news_content, two_text,
                            note=(world_risks.STEP_TWO_NOTE
                                  if is_world_risks else None)):
                        raise UserMessageError(
                            "The news list could not be prepared for the "
                            "second step.")
                    fit = _fit_read_list(
                        messages, two_text, two_stats, two_refs,
                        model_id, flask_app.config,
                        estimate=lambda msgs: assembled_prompt_size(
                            list(reversed(node_chain)), user_id, model_id,
                            msgs, msg_start, nodes_end, tools=agentic_tools,
                            reads=ca_reply_ids | news_reply_ids, whole=True),
                        fit=news_glean.fit_step_two,
                        prior="threads")
                    if fit.text is None:
                        return _refuse_glean_without_room(fit.rest)
                    news_content, news_stats, news_refs = (
                        fit.text, fit.stats, fit.refs)
                    if news_stats.get("cut_count"):
                        logger.info(
                            "Node %s: news step 2 left out %d shortlisted "
                            "articles for the budget (texts cut to %s)",
                            llm_node_id, news_stats["cut_count"],
                            news_stats.get("text_cap"))
                    news_glean.record_news_render(
                        llm_node, news_stats, news_refs, days=news_days,
                        steps=2, listed_external_ids=listed_ids,
                        step1=news_step1, scores=news_scores_by_id,
                        source=news_source)
                    db.session.commit()
                batch_mode = (needs_ca and not ca_live
                              and _read_batch_requested(llm_node))
                if batch_mode or batch_resp is not None:
                    response = None
                    break
                feed_schema = None
                if needs_ca:
                    from backend.utils.ca_feed import FEED_SCHEMA
                    feed_schema = FEED_SCHEMA
                elif needs_news:
                    # The tweet feed's fields, described for articles (or
                    # Sentinel's items); always a live call.
                    feed_schema = (world_risks.FEED_SCHEMA if is_world_risks
                                   else news_glean.NEWS_FEED_SCHEMA)
                if prewarm_token:
                    # #187: the cache entry the finalize pre-warm writes
                    # exists only once its request has been processed. Wait
                    # for it here, after the prompt is built, so building
                    # overlaps with the warm. Only the turn's first call.
                    from backend.utils.prompt_cache import wait_for_prewarm
                    wait_for_prewarm(flask_app.config, prewarm_token,
                                     llm_node_id)
                    prewarm_token = None
                cache_diag.system_hash = system_prefix_hash(
                    messages, system_msg_index)
                _check_still_allowed()
                try:
                    # A structured feed reply is JSON: never streamed.
                    response = _live_call(
                        llm_node,
                        lambda listener: cache_diag.call(
                            lambda baseline_id: LLMProvider.get_completion(
                                model_id, messages, api_keys,
                                tools=agentic_tools,
                                prompt_cache_key=f"loore-t{thread_root_id}",
                                output_schema=feed_schema,
                                cache_comparison_response_id=baseline_id,
                                listener=listener,
                                user_id=user_id,
                                max_tokens=reflection_output_cap,
                                **call_settings,
                            )),
                        stream=feed_schema is None)
                    if needs_ca:
                        if _read_on_hold():
                            return _drop_held_read(response)
                        response = _collect_feed(response)
                    elif needs_news:
                        if _read_on_hold():
                            return _drop_held_read(response)
                        response = _collect_news(response)
                    break  # Success
                except PromptTooLongError as e:
                    if attempt == MAX_RETRIES or not needs_export:
                        raise
                    max_export_tokens = reduce_export_tokens(
                        max_export_tokens, e.actual_tokens, e.max_tokens,
                        export_content=user_export_content
                    )
                    logger.warning(
                        f"Prompt too long ({e.actual_tokens} > {e.max_tokens}), "
                        f"retrying with max_export_tokens={max_export_tokens} "
                        f"(attempt {attempt + 2}/{MAX_RETRIES + 1})"
                    )
            # ── Helpers shared by the single-shot and retrieval paths ──────

            # Turn-scoped quote state (quote_labels is set up before the
            # first call). bumped_ext_ids guards the eager surfacing-history
            # bump to once per item per turn. Initialized HERE (not in the
            # loop) because _finalize also runs on the single-shot path that
            # never enters the loop.
            bumped_ext_ids = set()
            # References this turn's replies quote, logged as
            # recommendations once each (#352). The model chose them
            # during this turn: its placeholder's creation is the moment
            # its view of the user's marks was fixed.
            logged_ext_ids = set()
            quotes_decided_at = llm_node.created_at

            def _mark_written_from(target):
                """#689: a reply written from a payload that held X API
                posts (or text written from them) may repeat their words,
                so it carries the mark (Node.unlicensed_input), is stored
                at Chat at most, and every later licence decision reads
                it as Chat; Train is never offered for it. The same for a
                payload that held another person's writing in a shared
                thread (Circles, CIRCLE_INPUT) or an errand's pages
                (WEB_INPUT). Set on each node as it is finalized, from the
                licence as it then is. Other people's saved writing marks
                nothing (Peter, 2026-09-29)."""
                kind = licence.unlicensed_input
                target.unlicensed_input = kind
                if kind:
                    target.ai_usage = chat_at_most(target.ai_usage)

            if closing_reply is not None:
                closing_reply.mark_written_from = _mark_written_from

            def _finalize(target_node, resp):
                """Write *resp* as the final answer on *target_node* using the
                EXACT existing single-shot finalize behavior (cost log, Race B
                guard, content, tool calls, proposal auto-detect, _mode meta,
                status_reported marking, completed status, commit).

                Returns the result dict, or a 'cancelled' dict if the node was
                soft-deleted mid-generation.
                """
                # Canonicalize relative quote labels ({quote:A}) to absolute
                # markers first — everything downstream (storage, exports,
                # rendering, TTS) sees only absolute references.
                # Everything here reads the text as people see it; it is
                # stored with its language marks (f_marked).
                f_marked = _canonicalize_quote_labels(
                    resp["content"], quote_labels)
                f_llm_text = language_marks.visible(f_marked)
                # #179: strip hallucinated context-timestamp echoes from the
                # response edges before anything stores or speaks the text.
                f_scrubbed = strip_edge_timestamps(f_llm_text)
                if f_scrubbed != f_llm_text:
                    logger.info(
                        "Stripped edge timestamp(s) from LLM response "
                        "(model=%s, node=%s)", model_id, target_node.id)
                    f_llm_text = f_scrubbed
                if call_reply is not None:
                    f_llm_text = without_marker(f_llm_text)
                if closing_reply is not None:
                    closing_reply.take(f_llm_text, over=True, raw=f_marked)
                f_total_tokens = resp["total_tokens"]
                f_tool_calls = resp.get("tool_calls", [])
                f_truncated = resp.get("truncated", False)

                logger.info(
                    f"LLM response generated: {len(f_llm_text)} chars, "
                    f"{f_total_tokens} tokens, {len(f_tool_calls)} tool calls")

                # Step 4: Log API cost
                _progress(target_node, 90, 'Logging cost')
                # A reply cut off by a provider failure has no usage
                # figures to log (the call never completed). A batch
                # result an earlier collect already logged is not logged
                # again (_feed_cost_already_logged).
                if (not resp.get("cut_off")
                        and not _feed_cost_already_logged(target_node, resp)):
                    _log_api_cost(resp, target_node)
                    if call_reply is not None:
                        # At once: a call's failure rolls back (``lost``).
                        db.session.commit()
                        call_reply.unpaid = None

                if closing_reply is not None:
                    # Paid. The words, or the tools, were its last act: no
                    # text after them is needed.
                    db.session.commit()
                    closing_reply.calls += f_tool_calls
                    if closing_reply.is_empty() and not f_tool_calls:
                        closing_reply.leave(speech_turn)
                        return {
                            'parent_node_id': parent_node_id,
                            'llm_node_id': llm_node_id,
                            'status': 'cancelled',
                            'reason': 'nothing_to_add',
                        }
                    f_marked = closing_reply.content()
                    f_llm_text = language_marks.visible(f_marked)

                # Nothing to save: the output limit ran out before the model
                # wrote a word or a tool call. Fail the node (the cost row
                # above still commits with the failure) instead of storing a
                # blank reply marked completed.
                if (f_truncated and not f_llm_text.strip()
                        and not f_tool_calls):
                    logger.warning(
                        "Empty truncated reply: model=%s node=%s "
                        "output_tokens=%s", model_id, target_node.id,
                        resp.get("output_tokens"))
                    raise EmptyTruncatedReplyError()

                if call_reply is not None:
                    # Paid, whatever becomes of the reply; then: is it
                    # still this task's to write?
                    db.session.commit()
                    if not f_llm_text.strip():
                        raise CallStopped("listening")
                    call_reply.own(target_node)

                # A first reflection before the start: the reply is kept
                # within its visible length and ends at a sentence, also
                # when the output ceiling cut it (never mid-sentence, never
                # an error).
                if reflection_reply_cap and f_llm_text.strip():
                    from backend.utils.free_period import end_reply_cleanly
                    kept = end_reply_cleanly(f_llm_text, reflection_reply_cap,
                                             truncated=f_truncated)
                    if kept != f_llm_text:
                        logger.info(
                            "First reflection reply ended at a sentence: "
                            "node=%s %d -> %d chars", target_node.id,
                            len(f_llm_text), len(kept))
                        f_llm_text = kept

                # Step 5: Update the placeholder LLM node with the response
                _progress(target_node, 95, 'Finalizing', save=False)

                # Race B guard: re-fetch the target node and bail if it was
                # soft-deleted while we were generating. Without this we'd
                # write generated content into a tombstone-bound node and waste
                # both the compute and the storage until the 30-day wipe.
                db.session.refresh(target_node)
                if target_node.deleted_at is not None:
                    logger.warning(
                        "LLM target node %s was soft-deleted mid-generation; "
                        "discarding response", target_node.id,
                    )
                    target_node.llm_task_status = 'cancelled'
                    target_node.llm_task_progress = 100
                    db.session.commit()
                    return {
                        'parent_node_id': parent_node_id,
                        'llm_node_id': target_node.id,
                        'status': 'cancelled',
                        'reason': 'target_soft_deleted',
                    }

                # Surfacing history for every {quote_ext:ID} in the text, in
                # the same commit as the completion (a finalize that fails
                # past its first commit and is run again, as a batch collect
                # is, bumps once).
                _bump_surfaced_references(
                    f_llm_text, user_id, bumped_ext_ids, node=target_node,
                    decided_at=quotes_decided_at, picked_by=model_id,
                    already_logged=logged_ext_ids)

                target_node.set_content(
                    language_marks.carried(f_marked, f_llm_text),
                    **({"dek": call_reply.dek} if call_reply is not None
                       else {}))
                # The partial text goes in the same commit as the final.
                target_node.streaming_content = None
                # chars/4, NOT the provider's output_tokens: Node.token_count
                # is the platform's stable information-content measure (gates,
                # chunk windowing, balance decisions all sum it). Provider
                # tokenizer counts drift upward across model generations
                # (~1.5x chars/4 already), which skewed every window that
                # mixed LLM replies with chars/4-counted user text. Real
                # token usage lives in APICostLog.
                target_node.token_count = approximate_token_count(f_llm_text)

                # Step 5b: Execute tool calls if any
                f_tool_meta = None
                if f_tool_calls and in_others_thread:
                    # None was offered (#483); a call is not run.
                    logger.warning(
                        "Node %s: ignoring %d tool call(s) in a reply in "
                        "someone else's thread", target_node.id,
                        len(f_tool_calls))
                elif f_tool_calls and call_reply is not None:
                    # The rounds are used up; a call's tools only read, and
                    # nobody would see what they found.
                    logger.info("Live call: %d tool call(s) after the last "
                                "round not run", len(f_tool_calls))
                elif f_tool_calls:
                    logger.info(
                        f"Executing {len(f_tool_calls)} tool calls")
                    tool_results = _execute_tool_calls(
                        f_tool_calls, target_node, node_chain, user_id,
                        quote_labels=quote_labels, client=client,
                        hold=write_hold, licence=licence,
                        copies=artifact_copies,
                        window_references=window_references,
                    )
                    if f_truncated:
                        for tr in tool_results:
                            tr["response_truncated"] = True
                    f_tool_meta = tool_results

                # Step 5c: Auto-detect proposals in LLM text (agentic). Not
                # in a reply cut off mid-way: a half-written block would
                # become a proposal and supersede the pending one. Nor in a
                # read (a read prompt that is itself an agentic prompt keeps
                # is_agentic): its verdict is no proposal, and the todo
                # merge would run on the read's model, which may be read
                # only (2026-10-02).
                if (is_agentic and not needs_ca and not needs_news
                        and not in_others_thread
                        and call_reply is None
                        and not resp.get("cut_off")):
                    auto_drafts = _auto_create_drafts(
                        f_llm_text, target_node, node_chain, user_id,
                        sent_node_ids.union(cached_system_nodes),
                    )
                    if auto_drafts:
                        if f_tool_meta is None:
                            f_tool_meta = []
                        f_tool_meta.extend(auto_drafts)

                # Store source_mode for future mode-switch detection
                if is_agentic and source_mode:
                    if f_tool_meta is None:
                        f_tool_meta = []
                    f_tool_meta.append({
                        "name": "_mode",
                        # After the closing turn, too, the next reply is told
                        # whether it is heard or read.
                        "source_mode": (source_mode if call_reply is None
                                        and closing_reply is None
                                        else CALL_MODE),
                    })
                if call_reply is not None:
                    f_tool_meta = call_reply.tool_meta(
                        target_node, f_tool_meta)
                if closing_reply is not None:
                    closing_reply.keep_decisions(target_node)
                    f_tool_meta = closing_reply.meta() + (f_tool_meta or [])

                if f_tool_meta:
                    # Keep the node's "_batch" history in front of the
                    # turn's tool meta (a read under its own agentic prompt
                    # has both), so _close_batch_entry below still finds
                    # the entry to close.
                    f_tool_meta = _batch_history(target_node) + f_tool_meta
                    target_node.tool_calls_meta = json.dumps(f_tool_meta)

                # Mark proposal statuses as reported (deferred until
                # after LLM success so they re-inject on retry)
                if proposal_to_mark:
                    _mark_status_reported(proposal_to_mark)

                # {ca_tweets}: the batch entry closes in the same commit as
                # the completion (see _close_batch_entry).
                if resp.get("batch"):
                    _close_batch_entry(target_node, resp.get("batch_id"))

                _mark_written_from(target_node)
                _record_written_with(target_node)
                target_node.llm_task_status = 'completed'
                target_node.llm_task_progress = 100
                # Voice: mark TTS pending in the SAME commit as completion so
                # the frontend's POST /tts (fired the moment it polls
                # 'completed') sees the in-flight promise and doesn't
                # double-enqueue. A reply spoken while it streamed (#367)
                # already has its TTS under way.
                f_speech = (speech_turn.node(target_node.id)
                            if speech_turn is not None else None)
                f_dispatch_tts = (source_mode == "voice" and f_speech is None
                                  and not target_node.audio_tts_url)
                if closing_reply is not None:
                    f_dispatch_tts = closing_reply.finish_speech(
                        target_node, f_dispatch_tts)
                if f_dispatch_tts:
                    target_node.tts_task_status = 'pending'
                db.session.commit()
                if call_reply is not None:
                    call_reply.wake()
                if closing_reply is not None:
                    closing_reply.speak(speech_turn, over=True)
                elif f_speech is not None:
                    f_speech.release()
                if f_dispatch_tts:
                    _dispatch_voice_tts(target_node.id, user_id)
                if resp.get("batch"):
                    # The reply is saved: the batch's files can go (#667).
                    saved_batches.append(batch_entry)

                logger.info(
                    f"LLM completion successful, updated node "
                    f"{target_node.id}")

                f_result = {
                    'parent_node_id': parent_node_id,
                    'llm_node_id': target_node.id,
                    'status': 'completed',
                    'total_tokens': f_total_tokens,
                }
                if f_tool_meta:
                    # The task's result is kept by the result backend for
                    # a day; the record itself is on the node. Nothing
                    # reads this copy: it names the actions only.
                    from backend.utils.tool_meta import SHARED_TOOL_FIELDS
                    f_result['tool_calls_meta'] = [
                        {k: m[k] for k in SHARED_TOOL_FIELDS if k in m}
                        for m in f_tool_meta if isinstance(m, dict)]
                return f_result

            # ── Within-turn retrieval loop gating (#158) ───────────────────
            # Both agentic modes (text + voice) run the bounded within-turn
            # retrieval loop so read_artifact etc. resolve same-turn. Any
            # other (non-agentic) caller — source_mode None — stays single-shot.
            if batch_resp is not None:
                # The collecting run: the poll above found the batch ended
                # and holds its reply; the context was built for ca_refs.
                response = _marks_in_order(batch_resp)
                # Only a Read goes through a batch: one collected while its
                # owner's writing is on hold is dropped (#268), whether or
                # not its thread was hidden with the rest.
                if _read_on_hold():
                    return _drop_held_read(response)
                if ca_refs is not None:
                    response = _collect_feed(response)
                return _finalize(llm_node, response)
            if batch_mode:
                # First run: submit and re-queue for the first poll.
                from backend.utils.llm_batch import apply_batch_key_override
                batch_keys = apply_batch_key_override(
                    api_keys, flask_app.config)
                _check_still_allowed()
                _ca_batch_submit(
                    self, llm_node, model_id, api_model, messages,
                    batch_keys[provider], key_type, model_config,
                    ca_refs=ca_refs, provider=provider, user_id=user_id)

            if source_mode not in ("textmode", "voice"):
                # Single-shot: one model call, one node, no within-turn loop.
                return _finalize(llm_node, response)

            # ── Bounded within-turn tool loop (#158) ───────────────────────
            # When the model calls ANY tool, execute it, inject the result
            # back into `messages` as a plain user message (full content for
            # retrieval tools, a one-line status for action tools), finalize
            # the current node as an interim step, create a continuation
            # node, and re-call the model so it answers WITH the results in
            # the same turn. This matches the tool-use contract the model
            # expects — ending the turn on an action call left one-line
            # preambles ("noting this in memory") as the whole answer.
            rounds_done = 0
            while True:
                # In someone else's thread no tool was offered, so a call
                # is not run (#483; ignored again at the final step).
                response_tool_calls = (
                    [] if in_others_thread
                    else response.get("tool_calls", []))
                if call_reply is not None:
                    response_tool_calls = [
                        c for c in response_tool_calls
                        if c.get("name") in RETRIEVAL_TOOLS]
                # Quote markers ({quote:...} / {quote_ext:...}) are PURE
                # PRESENTATION — they render as cards and never trigger a
                # round. Query intent is a separate explicit act: the
                # read_full tool (in RETRIEVAL_TOOLS above). Labels
                # canonicalize here so the stored interim text is absolute.
                # (The old emit-a-marker-to-pull mechanic conflated the two
                # intents and duplicated nodes when the model quoted inside
                # a complete answer — staging pass, 2026-07-03.)
                resp_text = _canonicalize_quote_labels(
                    response.get("content") or "", quote_labels)

                # Race B guard on the node we're about to write to.
                if call_reply is not None:
                    call_reply.check()
                db.session.refresh(current_node)
                if current_node.deleted_at is not None:
                    logger.warning(
                        "LLM target node %s was soft-deleted mid-generation; "
                        "discarding response", current_node.id,
                    )
                    current_node.llm_task_status = 'cancelled'
                    current_node.llm_task_progress = 100
                    db.session.commit()
                    return {
                        'parent_node_id': parent_node_id,
                        'llm_node_id': current_node.id,
                        'status': 'cancelled',
                        'reason': 'target_soft_deleted',
                    }

                # INTERIM step: a tool call was made and budget remains.
                if response_tool_calls and rounds_done < MAX_RETRIEVAL_ROUNDS:
                    # Text-less rounds get a spoken-friendly placeholder
                    # naming what's happening (voice reads it aloud).
                    interim_fallback = _interim_fallback_text(
                        response_tool_calls)
                    # #179: scrub timestamp echoes from interim text too —
                    # it's stored on the interim node and spoken in voice.
                    interim_text = strip_edge_timestamps(
                        language_marks.visible(resp_text))
                    if closing_reply is not None:
                        closing_reply.take(interim_text, raw=resp_text)
                    if call_reply is not None:
                        interim_text = without_marker(interim_text)
                    # As it is stored, and shown to the model again.
                    interim_marked = language_marks.carried(
                        resp_text, interim_text) or interim_fallback
                    interim_truncated = response.get("truncated", False)
                    # Interim text is stored (and rendered) — record any
                    # references it already quotes.
                    _bump_surfaced_references(
                        interim_text, user_id, bumped_ext_ids,
                        node=current_node, decided_at=quotes_decided_at,
                        picked_by=model_id, already_logged=logged_ext_ids)

                    # Cost for THIS model call (every call costs).
                    _log_api_cost(response, current_node)
                    if call_reply is not None:
                        db.session.commit()
                        call_reply.unpaid = None

                    # Execute ALL tool calls on the interim node.
                    tool_results = _execute_tool_calls(
                        response_tool_calls, current_node, node_chain,
                        user_id, quote_labels=quote_labels, client=client,
                        hold=write_hold, licence=licence,
                        copies=artifact_copies,
                        window_references=window_references,
                    )
                    if interim_truncated:
                        for tr in tool_results:
                            tr["response_truncated"] = True

                    # Assign this turn's quote labels to fresh search results
                    # BEFORE building injections — the previews render them
                    # and canonicalization consumes them. Labels continue
                    # across rounds (A..Z, AA..) so two searches in one turn
                    # can't collide.
                    for tr in tool_results:
                        if (tr.get("name") != "semantic_search"
                                or tr.get("status") != "success"):
                            continue
                        for m in tr.get("matches") or []:
                            label = _next_quote_label(quote_labels)
                            m["label"] = label
                            quote_labels[label] = ("node", m["node_id"])
                        for m in tr.get("ext_matches") or []:
                            label = _next_quote_label(quote_labels)
                            m["label"] = label
                            quote_labels[label] = ("external", m["item_id"])

                    # Build the injection text for each tool call: retrieval
                    # tools re-resolve content from the encrypted row and pin
                    # the exact version read to the interim node (faithful
                    # export); action tools inject a one-line result. Every
                    # entry is marked handled here so the cross-turn scan
                    # won't double-inject. Errors and vanished artifacts are
                    # surfaced too, so the model isn't re-called blind.
                    injection_strings = []
                    # Each version shown is pinned to the interim node
                    # once (the pin's key is unique): a read and a
                    # refused write can show the same one.
                    pinned_here = (set() if closing_reply is None
                                   else closing_reply.pinned)

                    def _pin_shown(a_type, a_id):
                        if (a_type, a_id) in pinned_here:
                            return
                        pinned_here.add((a_type, a_id))
                        db.session.add(NodeContextArtifact(
                            node_id=current_node.id,
                            artifact_type=a_type,
                            artifact_id=a_id,
                        ))

                    for tr in tool_results:
                        tr["status_reported"] = True
                        if tr.get("name") == "update_artifact":
                            # The answer to the write: its version and what
                            # it changed, so the model can build on its own
                            # edit, or why nothing was saved (#604).
                            report = _artifact_write_report(
                                tr, user_id, licence=licence)
                            injection_strings.append(
                                f"[update_artifact: {report}]"
                                if tr.get("status") == "success"
                                else f"[{report}]")
                            # A refused write: the current text to retry
                            # against, this round only.
                            current, current_row = _artifact_current_text(
                                tr, user_id, licence=licence)
                            if current is not None:
                                injection_strings.append(current)
                                _pin_shown("user_artifact", current_row.id)
                                if artifact_copies is not None:
                                    artifact_copies.given(current_row)
                        elif tr.get("name") not in RETRIEVAL_TOOLS:
                            injection_strings.append(_action_result_text(tr))
                        elif tr.get("status") == "success":
                            text = _retrieval_injection_text(
                                tr, user_id, with_labels=True,
                                licence=licence)
                            if text is not None:
                                injection_strings.append(text)
                                a_type, a_id = _retrieval_pin(tr)
                                if a_type and a_id:
                                    _pin_shown(a_type, a_id)
                                if (a_type == "user_artifact"
                                        and artifact_copies is not None):
                                    # The row the text was just read from
                                    # (the session's own copy of it).
                                    artifact_copies.given(
                                        stored_version(a_id, user_id))
                            else:
                                injection_strings.append(
                                    f"[{tr.get('name')}: the requested item "
                                    f"is no longer available.]")
                        else:
                            injection_strings.append(
                                f"[{tr.get('name')} failed — "
                                f"{tr.get('error', 'unknown error')}]")

                    if not injection_strings:
                        injection_strings.append(
                            "[The requested items were unavailable.]")

                    tools_used.update(
                        t.get("name") for t in tool_results if t.get("name"))
                    _record_written_with(current_node)
                    if closing_reply is not None:
                        # One node holds all of the closing turn. Its words
                        # are complete: the tools go on in silence.
                        closing_reply.acted(response_tool_calls, tool_results)
                        closing_reply.store(current_node)
                        db.session.commit()
                        closing_reply.speak(speech_turn)
                        continuation = current_node
                    else:
                        # Finalize the interim node (NO _mode, NO proposal
                        # auto-detect — that belongs to the final answer only).
                        call_key = {}
                        if call_reply is not None:
                            call_reply.own(current_node)
                            call_key = {"dek": call_reply.dek}
                        current_node.set_content(interim_marked, **call_key)
                        current_node.streaming_content = None
                        current_node.token_count = approximate_token_count(
                            interim_text or interim_fallback)
                        current_node.tool_calls_meta = json.dumps(
                            tool_results if call_reply is None
                            else call_reply.tool_meta(current_node,
                                                      tool_results))
                        _mark_written_from(current_node)
                        current_node.llm_task_status = 'completed'
                        current_node.llm_task_progress = 100

                        # Create the continuation node that will hold the answer.
                        llm_user = User.query.filter_by(
                            username=model_id).first()
                        continuation = Node(
                            user_id=llm_user.id,
                            parent_id=current_node.id,
                            human_owner_id=user_id,
                            node_type="llm",
                            llm_model=model_id,
                            llm_task_status='processing',
                            # Spoken while it streams (#367): the browser opens
                            # its TTS stream as soon as it moves on to it.
                            tts_task_status=('processing'
                                             if speech_turn is not None
                                             else None),
                            tts_task_id=(LIVE_TTS_TASK_ID
                                         if speech_turn is not None else None),
                            # A new AI reply node: private, like the
                            # placeholder (Peter, 2026-11-12), with the
                            # audience pointer of the reply's first node
                            # (Circles: the thread it was written in, so it
                            # closes and is deleted with it).
                            privacy_level="private",
                            ai_usage=current_node.ai_usage,
                            audience_root_id=llm_node.audience_root_id,
                        )
                        continuation.set_content(
                            "[LLM response generation pending...]", **call_key)
                        continuation.token_count = approximate_token_count(
                            "[LLM response generation pending...]")
                        db.session.add(continuation)
                        db.session.flush()
                        current_node.continuation_node_id = continuation.id
                        # Voice: the interim step is now final content — kick off
                        # its TTS immediately so the user can play it while the
                        # continuation call below is still generating. Status is
                        # set in the same commit as completion (see _finalize).
                        interim_speech = (speech_turn.node(current_node.id)
                                          if speech_turn is not None else None)
                        interim_dispatch_tts = (source_mode == "voice"
                                                and interim_speech is None
                                                and not current_node.audio_tts_url)
                        if interim_dispatch_tts:
                            current_node.tts_task_status = 'pending'
                        if interim_speech is not None:
                            # A text-less round speaks its fallback line.
                            interim_speech.close(
                                extra_text=None if interim_text
                                else interim_fallback)
                        db.session.commit()
                        if call_reply is not None:
                            call_reply.steps.append(continuation.id)
                            call_reply.wake()
                        if interim_speech is not None:
                            interim_speech.release()
                            speech_turn.open_node(continuation)
                        if interim_dispatch_tts:
                            _dispatch_voice_tts(current_node.id, user_id)

                    # Inject the assistant turn + retrieved content into the
                    # message stream and re-call so the model answers WITH it.
                    injection_text = "\n\n".join(injection_strings)
                    # Final defense: even with per-pull caps, several pulls plus
                    # the previews could grow large. Cap the whole round's
                    # injection so the continuation call can't overflow.
                    if len(injection_text) > MAX_RETRIEVAL_INJECTION_CHARS:
                        injection_text = (
                            injection_text[:MAX_RETRIEVAL_INJECTION_CHARS]
                            + "\n[…retrieved content truncated to fit the "
                            "context window…]")
                    messages.append({
                        "role": "assistant",
                        "content": [{
                            "type": "text",
                            "text": interim_marked,
                        }],
                    })
                    messages.append({
                        "role": "user",
                        "content": [{
                            "type": "text",
                            "text": injection_text,
                        }],
                    })

                    current_node = continuation
                    rounds_done += 1

                    # What this round pulled in is in the payload now; the
                    # continuation goes out on the key the licence says.
                    # The calls before it carried only what the chain
                    # licensed and stay as sent (#325).
                    if licence.key_type != key_type:
                        key_type = licence.key_type
                        api_keys = get_api_keys_for_usage(
                            flask_app.config, key_type)

                    _progress(current_node, 40, 'Retrieving and continuing',
                              save=False)
                    # Continuation call. The base messages already had export
                    # reduction applied on the first call, and the injection is
                    # char-capped above — but accumulated rounds plus a near-full
                    # base can still tip over the window. Rather than fail the
                    # whole turn (the old behavior — a raw multi-million-token
                    # PromptTooLong surfaced to the user), drop this round's
                    # injection and let the model answer with what it has.

                    def _continuation_completion(listener):
                        # This call's prompt size, for its cost row (#648).
                        prompt_size["chars"] = _prompt_chars(
                            messages, agentic_tools)
                        return cache_diag.call(
                            lambda baseline_id: LLMProvider.get_completion(
                                model_id, messages, api_keys,
                                tools=agentic_tools,
                                # #189: same per-thread key as the first
                                # call so loop continuations route to
                                # the same OpenAI cache.
                                prompt_cache_key=f"loore-t{thread_root_id}",
                                cache_comparison_response_id=baseline_id,
                                listener=listener,
                                user_id=user_id,
                                **call_settings,
                            ))

                    def _call_continuation():
                        try:
                            return _live_call(
                                current_node, _continuation_completion)
                        except PromptTooLongError:
                            logger.warning(
                                "Continuation prompt too long after tool "
                                "round %d; dropping the injection and "
                                "answering without it", rounds_done,
                            )
                            messages[-1] = {
                                "role": "user",
                                "content": [{
                                    "type": "text",
                                    "text": (
                                        "[The retrieved content was too large "
                                        "to fit in context. Answer with what "
                                        "you already have, and let the user "
                                        "know you could only partially load "
                                        "the entries you referenced.]"),
                                }],
                            }
                            return _live_call(
                                current_node, _continuation_completion)

                    # The continuation sends the thread again: asked again
                    # (a setting can change mid-turn). A refusal fails this
                    # continuation node through the handler below; the
                    # interim step stays as it is.
                    if not _turn_still_readable(
                            [n.id for n in node_chain] + [llm_node.id],
                            chain_placeholder_ids):
                        from backend.utils.llm_nodes import AIUsageRefused
                        raise AIUsageRefused()
                    _check_still_allowed()

                    # Transient provider errors (overload, timeout) used to
                    # propagate here and kill the turn, stranding this
                    # continuation node at 'processing' forever. Retry a
                    # couple of times; a terminal failure raises and the
                    # task-level handler fails THIS node (not the completed
                    # interim). An account failure (#369) is not retried:
                    # it lasts until someone fixes the account.
                    response = None
                    for retry_delay in (*CONTINUATION_RETRY_DELAYS, None):
                        try:
                            response = _call_continuation()
                            break
                        except Exception as cont_exc:
                            # Nor a content-policy block: the same
                            # request would be blocked again.
                            if (retry_delay is None
                                    or _account_failure(cont_exc)
                                    or _policy_block(cont_exc)):
                                raise
                            logger.warning(
                                "Continuation call failed (%s); retrying "
                                "in %ss", cont_exc, retry_delay)
                            (time.sleep if call_reply is None
                             else call_reply.sleep)(retry_delay)
                    continue

                # FINAL answer: no retrieval (or budget exhausted).
                return _finalize(current_node, response)

        except CallStopped as stop:
            return call_reply.stopped(stop, speech_turn)
        except (Retry, Reject):
            # Batch poll re-queue ({ca_tweets}); the node stays 'processing'.
            # Reject: the re-queue could not be published (a worker on its
            # way down); the node is still 'processing', so the backstop
            # (resume_stuck_feed_batches) picks it up once the heartbeat
            # is stale.
            raise
        except Exception as e:
            if call_reply is not None and call_reply.lost(current_node.id):
                # Stopped or removed meanwhile: nothing failed.
                return call_reply.stopped(CallStopped(), speech_turn)
            if closing_reply is not None and closing_reply.failed(
                    current_node, speech_turn):
                # What it said, or did, stands; the rest is left out.
                logger.exception("Live call: closing turn %s ended early",
                                 llm_node_id)
                return {'parent_node_id': parent_node_id,
                        'llm_node_id': llm_node_id, 'status': 'completed'}
            error = e
            error_message = reply_error_text(e)
            if batch_entry is not None:
                # The batch outlives this run. While it is submitted only
                # the provider's verdict on the item (BatchItemFailed), a
                # reply the collect cannot use (FeedReplyError, or an empty
                # cut-off reply — EmptyTruncatedReplyError: the stored
                # result is immutable, so every re-collect would fail the
                # same way) and the poll cap fail the node; anything else
                # (a restart mid-render, KMS, the network, a 5xx on
                # retrieve, the DB) is logged and polled again, the entry
                # still submitted.
                batch_id = batch_entry.get("batch_id")
                if isinstance(e, MaxRetriesExceededError):
                    error_message = CA_BATCH_GAVE_UP_TEXT
                elif not isinstance(e, (BatchItemFailed, FeedReplyError,
                                        EmptyTruncatedReplyError)):
                    logger.warning(
                        "Node %s: error with batch %s submitted (poll %s); "
                        "polling again: %s", llm_node_id, batch_id,
                        _task_retries(self), e, exc_info=True)
                    # Drop this run's uncommitted half-work; the next run
                    # redoes it from the provider's result.
                    db.session.rollback()
                    try:
                        raise self.retry(countdown=CA_BATCH_POLL_SECONDS,
                                         max_retries=CA_BATCH_MAX_POLLS)
                    except MaxRetriesExceededError as cap:
                        error = cap
                        if _account_failure(e):
                            # An account failure's text is already the
                            # user's message (#369). The task fails
                            # because of it: chained as the cause (not
                            # only __context__), Sentry groups this
                            # failure under the account failure's issue.
                            cap.__cause__ = e
                            error_message = reply_error_text(e)
                        else:
                            error_message = CA_BATCH_GAVE_UP_TEXT
            from backend.utils.error_privacy import describe_exception
            logger.error(
                "LLM completion error for node %s: %s", llm_node_id,
                describe_exception(e), exc_info=True)
            # Fail the node in flight: mid-loop that's the continuation
            # placeholder. Failing llm_node here instead used to clobber the
            # completed interim step's status and strand the continuation at
            # 'processing' forever.
            current_node.llm_task_status = 'failed'
            current_node.llm_task_error = error_message
            current_node.streaming_content = None
            db.session.commit()
            if call_reply is not None:
                call_reply.wake()
            if batch_entry is not None and isinstance(
                    e, (BatchItemFailed, FeedReplyError,
                        EmptyTruncatedReplyError)):
                # The batch has ended and its outcome is saved on the
                # node: its files can go (#667). Not after the poll cap,
                # when the batch may still be running.
                saved_batches.append(batch_entry)
            if speech_turn is not None:
                speech_turn.abort()
            raise error
        finally:
            # The turn's remaining audio (the tail of the last reply) is
            # generated before the task ends.
            if speech_turn is not None:
                speech_turn.finish()
            if call_reply is not None:
                call_reply.clean_up()
            for saved_entry in saved_batches:
                _delete_batch_files(saved_entry)
