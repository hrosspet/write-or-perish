import json
"""Shared factory for creating LLM placeholder nodes."""

from flask import current_app

from backend.models import Node, User
from backend.extensions import db
from backend.utils.placeholders import (
    CA_TWEETS_PATTERN, check_ca_tweets_access, check_ca_tweets_options,
    check_user_export_plan, validate_ca_tweets_placeholders,
    validate_user_export_placeholders,
)
from backend.utils.ca_feed import (
    FEED_AI_USAGE, READ_FURTHER_MARKER, READ_PROMPT_KEYS, ca_turn,
    read_reply_ids,
)
from backend.utils.privacy import AI_ALLOWED, INPUT_MARKS
from backend.utils.client_platform import CLIENT_MARKER, request_client


_MAX_ANCESTRY_HOPS = 1000


# ── No reply where AI may not read (Peter, 2026-10-01) ───────────────────
# A reply sends its thread to a model. It is generated only when every
# node it would send, and the reply itself, has an ai_usage that lets AI
# read it ('chat' / 'train'): the rule the web applies when it switches
# auto-generate off (frontend/src/utils/aiUsage.js contextAllowsAi).
AI_USAGE_NONE_CODE = "ai_usage_none"
REPLY_REFUSED_MESSAGE = (
    "AI usage is set to None here, so Loore keeps this thread away from AI "
    "and doesn't reply.")
# The account's Default AI usage is None (Peter, 2026-12-14: "account ai
# usage None means no AI requests go out"): no reply, no transcription,
# whatever an entry or a thread is set to. Scope "account".
ACCOUNT_REFUSED_MESSAGE = (
    "Your account's AI usage is set to None, so nothing is sent to an AI. "
    "You can change this on your Account page.")
VOICE_REFUSED_ACCOUNT_MESSAGE = (
    "Voice mode needs AI to listen and reply. Your Default AI usage is set "
    "to None, so Loore keeps your entries away from AI. You can change it "
    "in Account settings.")
VOICE_REFUSED_THREAD_MESSAGE = (
    "Voice mode needs AI to listen and reply. AI usage in this thread is "
    "set to None, so Loore keeps it away from AI. You can change it when "
    "you edit the thread's entries, and the default for new entries in "
    "Account settings.")


class AIUsageRefused(Exception):
    """A reply would send text to a model that its ai_usage keeps away
    from AI. ``scope`` says whose setting decided it: "thread" (a node
    the reply would read) or "account" (the account's Default AI usage,
    which a new entry would take). HTTP callers answer 403 with
    ``{"error", "code": "ai_usage_none", "scope"}``
    (ai_usage_refused_response; backend/__init__.py registers the same
    answer for any route that lets it escape)."""

    code = AI_USAGE_NONE_CODE

    def __init__(self, message=REPLY_REFUSED_MESSAGE, scope="thread"):
        super().__init__(message)
        self.message = message
        self.scope = scope


# ── Circles: AI replies in a shared thread ──────────────────────────────
# Every current member of a shared thread (the author and the readers)
# may ask for an AI reply under any node of the thread they can read, as
# in a private thread. The reply is the requester's (human_owner_id), is
# written by the requester's own model on the chat key, and joins the
# thread's audience unless the requester keeps it private. Nothing is
# generated in someone else's thread on its own.
CIRCLE_ENTRY_NONE_MESSAGE = (
    "The author set this entry's AI usage to None, so no AI can read it.")
CIRCLE_THREAD_MESSAGE = (
    "An AI reply in a shared thread is made on an entry or a reply of "
    "that thread.")
CIRCLE_CLOSED_MESSAGE = (
    "This thread is closed to you now, so Loore can't read it for you "
    "either.")
CIRCLE_VOICE_MESSAGE = (
    "Voice Mode is not available in a thread someone else shared with "
    "you.")


def circle_reply_ai_usage(user):
    """The ai_usage of an AI reply a member asks for in someone else's
    shared thread: 'chat', never 'train' (it is written from other
    people's entries), and the account's 'none' when the member keeps AI
    out altogether (then refused)."""
    default = getattr(user, "default_ai_usage", None) or "none"
    return "chat" if default in AI_ALLOWED else default


def model_display_name(model_id):
    """The name a model is shown by ("Claude Fable 5.2"), else its id."""
    spec = (current_app.config.get("SUPPORTED_MODELS") or {}).get(model_id)
    return (spec or {}).get("display_name") or model_id or "AI"


def circle_reply_label(model_id, requester_username):
    """How an AI reply in a shared thread is named, on screen and in the
    prompt of another member's reply: "<model> via @<requester>"."""
    name = model_display_name(model_id)
    return f"{name} via @{requester_username}" if requester_username else name


def llm_label_fields(node):
    """Serialized fields that name an AI reply written in a shared thread
    (Circles): ``llm_label`` and ``human_owner_username``. Empty for
    every other node."""
    if (getattr(node, "node_type", None) != "llm"
            or node.audience_root_id is None):
        return {}
    owner = (db.session.get(User, node.human_owner_id)
             if node.human_owner_id else None)
    username = owner.username if owner is not None else None
    return {"llm_label": circle_reply_label(node.llm_model, username),
            "human_owner_username": username}


def ai_usage_refused_response(exc=None):
    """The 403 answer for a refused reply or voice turn."""
    from flask import jsonify
    exc = exc or AIUsageRefused()
    return jsonify({"error": exc.message, "code": exc.code,
                    "scope": exc.scope}), 403


# ── A read-only model never answers a chat turn (Peter, 2026-10-02) ──────
# A model with "chat": False runs reads only. A reply that is not a read
# and was asked for on one is refused, not moved to the chat default: the
# chat default can be another provider, and "Changing providers is however
# never acceptable", not even as a fallback (Peter, 2026-10-02).
READ_ONLY_MODEL_CODE = "model_read_only"


class ReadOnlyModelRefused(Exception):
    """A reply that is not a read was asked for on a read-only model.
    HTTP callers answer 400 ``{"error", "code": "model_read_only",
    "model"}`` (read_only_model_response; backend/__init__.py registers
    the same answer for any route that lets it escape). Raised before
    anything is written."""

    code = READ_ONLY_MODEL_CODE

    def __init__(self, model_id):
        cfg = current_app.config.get("SUPPORTED_MODELS", {}).get(model_id) or {}
        self.model_id = model_id
        self.model_name = cfg.get("display_name") or model_id
        self.message = (f"{self.model_name} is only for Read. Choose another "
                        "model for replies.")
        super().__init__(self.message)


def read_only_model_response(exc):
    """The 400 answer for a reply refused on a read-only model."""
    from flask import jsonify
    return jsonify({"error": exc.message, "code": exc.code,
                    "model": exc.model_id}), 400


def is_active_model(model_id):
    """A SUPPORTED_MODELS key that is not deprecated."""
    cfg = current_app.config.get("SUPPORTED_MODELS", {}).get(model_id)
    return cfg is not None and not cfg.get("deprecated")


def is_read_model(model_id):
    """An active model a read may run on (the "read" flag, #355)."""
    cfg = current_app.config.get("SUPPORTED_MODELS", {}).get(model_id)
    return cfg is not None and not cfg.get("deprecated") and bool(cfg.get("read"))


def is_chat_model(model_id):
    """An active model that anything other than a read may run on: a
    reply, a Voice / Text mode turn, the account preference and the
    background work it drives. ``"chat": False`` makes a model read only
    (Peter, 2026-10-02); absent means True."""
    if not is_active_model(model_id):
        return False
    cfg = current_app.config["SUPPORTED_MODELS"][model_id]
    return bool(cfg.get("chat", True))


# ── A saved model keeps its provider (#487) ──────────────────────────────
# A model no longer offered for chat (deprecated, read only, or removed
# from SUPPORTED_MODELS) can still be saved: an account preference, a
# thread's last reply, a stored session's model, a page opened before the
# deprecation. What runs in its place is a model of the same provider:
# the newer model named to replace it ("replaced_by": GPT-6 Astra →
# GPT-6.2 Astra, GPT-6 Sol → GPT-6.2 Sol, Peter 2026-11-24), else the
# user's own model there if they have one, else that provider's
# default. Never another provider's: "A user's model is theirs" (Peter,
# 2026-10-02; #418, #487).
CHAT_MODEL_KEYS = {
    "anthropic": "CHAT_MODEL_ANTHROPIC",
    "openai": "CHAT_MODEL_OPENAI",
}
# Loore's first model, from before SUPPORTED_MODELS; still on the oldest
# replies.
LEGACY_MODEL_PROVIDERS = {"gpt-4.5-preview": "openai"}
# The provider of a saved id whose SUPPORTED_MODELS entry was removed.
_MODEL_ID_PREFIXES = (("claude-", "anthropic"), ("gpt-", "openai"))


def saved_model_provider(model_id):
    """The provider of a model id that was saved or sent: its
    SUPPORTED_MODELS entry's, else the legacy id's, else the id's prefix
    ("claude-" Anthropic, "gpt-" OpenAI) for an entry removed since.
    None when none of these tells."""
    if not model_id:
        return None
    cfg = current_app.config.get("SUPPORTED_MODELS", {}).get(model_id)
    if cfg is not None:
        return cfg.get("provider")
    if model_id in LEGACY_MODEL_PROVIDERS:
        return LEGACY_MODEL_PROVIDERS[model_id]
    return next((provider for prefix, provider in _MODEL_ID_PREFIXES
                 if model_id.startswith(prefix)), None)


def provider_chat_model(provider):
    """*provider*'s default chat model: DEFAULT_LLM_MODEL (LLM_NAME) when
    it is that provider's, else the provider's own setting
    (CHAT_MODEL_ANTHROPIC / CHAT_MODEL_OPENAI) while it is an active chat
    model of that provider. None otherwise, never another provider's
    model (the boot check, validate_default_model, rules that out for
    the configured providers)."""
    if not provider:
        return None
    default = current_app.config.get("DEFAULT_LLM_MODEL")
    if is_chat_model(default) and saved_model_provider(default) == provider:
        return default
    key = CHAT_MODEL_KEYS.get(provider)
    model_id = current_app.config.get(key) if key else None
    if is_chat_model(model_id) and saved_model_provider(model_id) == provider:
        return model_id
    return None


def successor_model(model_id):
    """The active model named to take the place of *model_id*, a retired
    model: its SUPPORTED_MODELS entry's ``replaced_by`` (GPT-6 Sol →
    GPT-6.2 Sol), followed on while the named model is retired too (a
    later retirement of GPT-6.2 Sol with a replacement of its own). Only
    a model of the same provider counts (the boot check,
    validate_model_successors, rules out any other). None when no
    entry on the way names one."""
    supported = current_app.config.get("SUPPORTED_MODELS", {})
    provider = saved_model_provider(model_id)
    seen = {model_id}
    current = model_id
    while True:
        named = (supported.get(current) or {}).get("replaced_by")
        if (not named or named in seen
                or saved_model_provider(named) != provider):
            return None
        if is_active_model(named):
            return named
        seen.add(named)
        current = named


def current_read_model(model_id):
    """*model_id* while it is an active read model, else the read model
    named to replace it (successor_model; GPT-6 Sol → GPT-6.2 Sol), else
    None."""
    if is_read_model(model_id):
        return model_id
    successor = successor_model(model_id)
    return successor if is_read_model(successor) else None


def same_provider_chat_model(model_id, *candidates):
    """The chat model that runs in place of *model_id*, a saved model no
    longer offered for chat: the model named to replace it
    (successor_model: GPT-6 Astra → GPT-6.2 Astra) while it is an active
    chat model; else the first of *candidates* (the thread's and the
    user's own models, nearest first) that is an active chat model of
    the same provider, else that provider's default
    (provider_chat_model). None when the provider can't be told or has
    no chat model."""
    provider = saved_model_provider(model_id)
    if provider is None:
        return None
    successor = successor_model(model_id)
    if is_chat_model(successor):
        return successor
    for candidate in candidates:
        if (is_chat_model(candidate)
                and saved_model_provider(candidate) == provider):
            return candidate
    return provider_chat_model(provider)


def effective_preferred_model(user):
    """The chat model the user's saved model stands for: the saved model
    while it is still offered for chat; a model no longer offered
    (deprecated, read only, removed) is replaced with its provider's
    default (same_provider_chat_model, #487). The saved value stays as
    it is. None without a saved model, or when its provider can't be
    told. The reply routes, the background tasks and the Account page
    all read it, so they agree."""
    pref = getattr(user, "preferred_model", None) if user is not None else None
    if not pref:
        return None
    if is_chat_model(pref):
        return pref
    return same_provider_chat_model(pref)


def default_model_for(user):
    """The model a user's background work (profile, digest, recent
    context) runs on: their preference (effective_preferred_model: its
    provider's default once it is no longer offered), else
    DEFAULT_LLM_MODEL."""
    return (effective_preferred_model(user)
            or current_app.config.get("DEFAULT_LLM_MODEL", "claude-opus-4.6"))


def poll_draft_model(poll_model_id, user):
    """The model a poll draft for *user* runs on, or None when no draft is
    made for them. A draft reads the person's own material (their profile,
    recent summary and intentions, or their recent writing), so it runs
    only on the person's own provider: the provider of default_model_for
    (their saved model, its provider's default once it is no longer
    offered, else DEFAULT_LLM_MODEL), the provider their profile, recent
    context and intentions run on (Peter, 2026-12-10: "a draft is made
    only with the person's own provider, or not at all").

    Which model of that provider: the poll's model (*poll_model_id*, else
    DEFAULT_LLM_MODEL) while it is an active chat model of the person's
    provider, so a person on the poll's provider gets the model the admin
    chose; else the person's own model (default_model_for), the rule a
    saved model no longer offered follows (same_provider_chat_model: the
    user's own model of the provider first, else the provider's default).
    No table maps one provider's model to another's.

    None, and no draft: the provider can't be told, or the saved model's
    provider has no chat model left (default_model_for then falls back to
    DEFAULT_LLM_MODEL, which may be another provider's: never used here,
    as tasks/intentions.model_for_user refuses it), or the person's model
    is not an active chat model. Never another provider's model."""
    own = default_model_for(user)
    provider = saved_model_provider(own)
    saved = saved_model_provider(getattr(user, "preferred_model", None))
    if provider is None or (saved is not None and saved != provider):
        return None
    poll_model = (poll_model_id
                  or current_app.config.get("DEFAULT_LLM_MODEL"))
    if (is_chat_model(poll_model)
            and saved_model_provider(poll_model) == provider):
        return poll_model
    return own if is_chat_model(own) else None


def _is_llm(node):
    return node.node_type == "llm" or bool(node.llm_model)


def _has_read_marker(node):
    """Entry names are read without decrypting (utils/tool_record): the
    chain walk reads no text."""
    from backend.utils.tool_record import entry_names
    return READ_FURTHER_MARKER in entry_names(node)


def _has_news_marker(node):
    """"Glean news" (or World risks) pressed inside its own thread (a
    further marker)."""
    from backend.utils.news_glean import FURTHER_MARKERS
    from backend.utils.tool_record import entry_names
    return bool(set(FURTHER_MARKERS) & set(entry_names(node)))


class _Chain:
    """*node*'s ancestor chain, nearest first, with what the model rules
    read loaded in bulk: two queries for the chain
    (thread_tree.ancestor_chain), at most one for prompt keys held only
    by a linked prompt, two for the read replies (ca_feed.read_reply_ids)
    — the same count on a 400-node thread as on a 4-node one. A per-level
    walk lazy-loaded the parent, its prompt link and each reply's render
    and picks (~1,000 queries on a 400-node thread, #356 review).

    ``rendered`` are the read replies the completion task counts (a
    render, picks or a batch). ``reads`` adds the reads it has not
    rendered yet — a pending or failed "Read further" (its marker) and
    any reply directly under a read prompt — for the default-model walks,
    where a failed read on Luna must not become the chat default either.
    """

    def __init__(self, node):
        from backend.models import NodeContextArtifact, UserPrompt
        from backend.utils.thread_tree import ancestor_chain
        # token_count and continuation_node_id: the size of the reply's
        # prompt (utils/thread_size, #648). origin: an imported reply is
        # no model Loore ran for the user (resolve_chat_model, #784).
        self.nodes = [] if node is None else ancestor_chain(
            node.id, Node.id, Node.parent_id, Node.node_type, Node.llm_model,
            Node.deleted_at, Node.prompt_key, Node.tool_calls_meta_stored,
            Node.ai_usage, Node.user_id, Node.human_owner_id,
            Node.privacy_level, Node.audience_root_id,
            Node.token_count, Node.continuation_node_id,
            Node.origin, max_depth=_MAX_ANCESTRY_HOPS)
        self.keys = {n.id: n.prompt_key for n in self.nodes if n.prompt_key}
        linked = [n.id for n in self.nodes if not n.prompt_key]
        if linked:
            self.keys.update(
                db.session.query(NodeContextArtifact.node_id,
                                 UserPrompt.prompt_key)
                .join(UserPrompt, UserPrompt.id == NodeContextArtifact.artifact_id)
                .filter(NodeContextArtifact.node_id.in_(linked),
                        NodeContextArtifact.artifact_type == "prompt")
                .all())
        self.rendered = read_reply_ids(self.nodes)
        self.reads = set()
        for i, n in enumerate(self.nodes):
            if not _is_llm(n):
                continue
            parent = self.nodes[i + 1] if i + 1 < len(self.nodes) else None
            if (n.id in self.rendered or _has_read_marker(n)
                    or (parent is not None and parent.deleted_at is None
                        and self.keys.get(parent.id) in READ_PROMPT_KEYS)):
                self.reads.add(n.id)
        # The news glean's replies (NEWS_GLEAN_V1, utils/news_glean) are
        # reads too: on a read model, never the chat default, never the
        # provider of the conversation around them. Kept apart from
        # ``rendered``, which the tweets' turn rule reads.
        from backend.utils import news_glean
        self.news_rendered = news_glean.news_reply_ids(self.nodes)
        for i, n in enumerate(self.nodes):
            if not _is_llm(n):
                continue
            parent = self.nodes[i + 1] if i + 1 < len(self.nodes) else None
            if (n.id in self.news_rendered or _has_news_marker(n)
                    or (parent is not None and parent.deleted_at is None
                        and self.keys.get(parent.id)
                        in news_glean.NEWS_PROMPT_KEYS)):
                self.reads.add(n.id)

    def only(self, nodes):
        """This chain without the nodes that are not in *nodes* (rows or
        objects), for a reply that is written from those alone (Circles,
        circles.thread_only_chain)."""
        import copy
        keep = {n.id for n in nodes}
        cut = copy.copy(self)
        cut.nodes = [n for n in self.nodes if n.id in keep]
        return cut

    def foreign_shared(self, user_id):
        """The nearest node of the chain that is another person's
        circle-shared content for *user_id* (privacy.foreign_shared) and
        that *user_id* can read, else None: a reply for the user there
        is a reply in someone else's shared thread."""
        from backend.utils.privacy import (
            can_user_see_node_or_placeholder, foreign_shared,
            pointers_may_exist)
        if not pointers_may_exist():
            return None        # nothing is shared anywhere: no extra walk
        for n in self.nodes:
            if not can_user_see_node_or_placeholder(n, user_id):
                return None
            if n.deleted_at is None and foreign_shared(n, user_id):
                return n
        return None

    def unreadable(self, user_id, as_ai=True):
        """The nearest node a reply for *user_id* would send to the model
        whose ai_usage keeps AI out, else None. The walk is the completion
        task's (_load_node_chain): up from the node while *user_id* can
        see it or its placeholder. A deleted node, or one hidden with its
        owner's deleted account (#269), is passed over: the task sends a
        notice in its place, never its text."""
        from backend.utils.privacy import (
            can_user_see_node_or_placeholder, can_user_see_node_or_tombstone,
            shown_as_deleted,
        )
        from backend.utils.public_threads import passes_through
        below = None
        for i, n in enumerate(self.nodes):
            seen = (can_user_see_node_or_tombstone if i == 0
                    else can_user_see_node_or_placeholder)
            if not seen(n, user_id, as_ai=as_ai):
                # As the task (privacy.reply_context_nodes): a prompt
                # entry the user may not read is left out and the walk
                # goes on above it.
                if below is not None and passes_through(n, below):
                    continue
                return None
            below = n
            if (not shown_as_deleted(n, user_id)
                    and n.ai_usage not in AI_ALLOWED):
                return n
            # The account's None also holds for its entries when someone
            # else asks in the same thread: the entry being answered is
            # refused exactly as one marked 'none' (same answer, so a
            # reader learns nothing of the account); further up, the
            # context builder leaves such entries out quietly
            # (tasks/llm_completion._load_node_chain).
            if i == 0 and not shown_as_deleted(n, user_id):
                from backend.utils.privacy import (
                    node_owner_id, owners_without_ai,
                )
                owner = node_owner_id(n)
                # The asker's own account is the account check's
                # (reply_refusal, voice_turn_refusal).
                if (owner is not None and owner != user_id
                        and owners_without_ai({owner})):
                    return n
        return None

    def llm_replies(self):
        """Alive LLM replies, nearest first. Tombstones are skipped: a
        soft-deleted reply's ``llm_model`` is still set (only ``content``
        gets wiped at +30d) but the node is meant to be invisible."""
        return [n for n in self.nodes
                if n.deleted_at is None and n.node_type == "llm" and n.llm_model]


def _loore_reply_for(node, user_id):
    """Whether the AI reply *node* is one Loore made for *user_id*: the
    user is its human owner (as glean_provider counts them), and it was
    written in Loore, not imported (Node.origin NULL). Another member's
    reply in a shared thread, and a reply from an imported ChatGPT or
    Claude conversation, are not models this user chose in Loore."""
    return (user_id is not None
            and (node.human_owner_id or node.user_id) == user_id
            and getattr(node, "origin", None) is None)


def resolve_chat_model(parent_node, user, chain=None):
    """The model for a (non-read) reply under *parent_node* when the
    caller supplied none, and where it came from:

      1. ("predecessor") the closest ancestor LLM reply that Loore made
         for *user* (_loore_reply_for): its ``llm_model``. Reads are
         skipped: a read runs on a read model (Luna), and that must not
         become the default for the conversation around it. Another
         member's reply and an imported reply are skipped too (#784):
         following them would send the user's words to a provider they
         never chose in Loore.
      2. ("user_preference") ``user.preferred_model``
         (effective_preferred_model: its provider's default once it is
         no longer offered).
      3. ("default") ``DEFAULT_LLM_MODEL`` from the Flask config / env.

    If the closest such reply is on a model recognized but not usable for
    chat (deprecated, read only, or the historical ``gpt-4.5-preview``
    legacy id), the walk stops there and the thread stays with that
    model's provider (#487): the model named to replace it (GPT-6 Astra
    → GPT-6.2 Astra), else the user's account model when it is that
    provider's, else the provider's default (same_provider_chat_model),
    still "predecessor". Walking past it to find an even older active
    model would pick a model nobody chose for this point of the thread.
    Truly-unknown ids keep walking: placeholder rows from data
    migrations ("chatgpt", "claude-web").
    """
    supported = current_app.config.get("SUPPORTED_MODELS", {})
    chain = chain or _Chain(parent_node)
    user_id = getattr(user, "id", None)
    # Circles: a reply in someone else's shared thread runs on the
    # requester's own model. No reply made for another person sets it,
    # in the thread or above it (the author's private replies above her
    # entry are not the requester's to read, let alone to follow).
    # _loore_reply_for (#784) now skips every reply made for another
    # person, anywhere; the Circles checks below say the same for shared
    # threads.
    own_only = user_id is not None and in_others_shared_thread(
        parent_node, user_id, chain=chain)
    for node in chain.llm_replies():
        if node.id in chain.reads or not _loore_reply_for(node, user_id):
            continue
        if own_only and node.human_owner_id != user_id:
            continue
        # Circles only: a reply made for another person in a shared
        # thread never sets this user's model ("A user's model is
        # theirs"). The user's own earlier reply there does, as in any
        # thread. Everywhere else the walk is as it was.
        if (node.privacy_level == "circles" and node.audience_root_id
                and user_id is not None and node.human_owner_id is not None
                and node.human_owner_id != user_id):
            continue
        if is_chat_model(node.llm_model):
            return node.llm_model, "predecessor"
        if (node.llm_model in supported
                or node.llm_model in LEGACY_MODEL_PROVIDERS):
            replacement = same_provider_chat_model(
                node.llm_model, effective_preferred_model(user))
            if replacement:
                return replacement, "predecessor"
            break

    pref = effective_preferred_model(user)
    if pref:
        return pref, "user_preference"
    return (current_app.config.get("DEFAULT_LLM_MODEL", "claude-opus-4.6"),
            "default")


def glean_provider(anchor_node, user, chain=None):
    """The provider of a glean's DEFAULT model under *anchor_node* for
    *user*: the provider of the user's own conversation there — the
    closest chat reply in the thread that was made FOR this user (their
    own AI reply: human owner == user), also on a model no longer
    offered, else their account model (also when no longer offered: its
    provider, effective_preferred_model), else the server default.
    Replies made for someone else (another user's AI reply higher up a
    public thread) never count. The provider picks
    which glean setting is the default (GLEAN_MODEL_ANTHROPIC /
    GLEAN_MODEL_OPENAI); during Glean's testing both are GPT-5.6 Luna
    (Peter, 2026-10-14). The user may pick another provider's model in
    the Glean picker (glean.may_choose_glean_model)."""
    from backend.utils.glean import model_provider
    supported = current_app.config.get("SUPPORTED_MODELS", {})
    chain = chain or _Chain(anchor_node)
    user_id = getattr(user, "id", None)
    for node in chain.llm_replies():
        if node.id in chain.reads or user_id is None:
            continue
        if (node.human_owner_id or node.user_id) != user_id:
            continue
        if node.llm_model in supported:
            # Also on a model no longer offered: the thread stays with
            # its provider, as its next chat reply does (#487).
            return model_provider(node.llm_model)
    return model_provider(
        effective_preferred_model(user)
        or current_app.config.get("DEFAULT_LLM_MODEL", "claude-opus-4.6"))


def resolve_read_model(anchor_node, chain=None, user=None):
    """The model for a read under *anchor_node* (None for a fresh thread)
    when the request named none: the closest earlier read's model while it
    is still a read model ("predecessor"), else the default. Chat replies
    in between are skipped, so a conversation held on Opus never carries
    into the next read. There is no per-user read preference (#355).

    With *user* (every glean, #435; also the Glean picker's default) the
    default follows the provider of the user's chat model
    (glean_provider): an earlier read of the user's own in the thread on
    that provider ("predecessor", so "glean again" keeps a model the user
    picked there), else the glean model set for that provider
    (GLEAN_MODEL_ANTHROPIC / GLEAN_MODEL_OPENAI, "provider_default").
    During Glean's testing both settings are GPT-5.6 Luna, so an
    Anthropic user's default is an OpenAI model (Peter, 2026-10-14); the
    per-provider settings remain for later. Only a user who may choose
    the model (glean.may_choose_glean_model) gets the predecessor, and
    only one of their own choices (glean.glean_choices); anyone else
    always the provider's glean model. Raises GleanModelUnavailable
    when the provider can't be resolved or has no glean model: never
    READ_DEFAULT_MODEL in its place. Without a user, READ_DEFAULT_MODEL
    ("default").

    An account that keeps to one provider (glean.kept_provider; Peter,
    2026-12-21) has that provider in place of the thread's: its earlier
    read on a model of that provider, else that provider's glean model
    for such accounts (glean.kept_glean_model: Haiku 5.5 for Anthropic,
    GPT-5.6 Luna for OpenAI). It may pick the other provider's model for
    a run (glean.glean_choices: "that's their own choice"), but such a
    run never becomes its default: neither the thread nor an earlier
    read carries it to the provider it refused."""
    from backend.utils.glean import (
        GleanModelUnavailable, glean_choices, glean_model_for_provider,
        kept_glean_model, kept_provider, keeps_to_one_provider,
        may_choose_glean_model, model_provider,
    )
    chain = chain or _Chain(anchor_node)
    if user is None:
        for node in chain.llm_replies():
            if node.id not in chain.reads:
                continue
            # A read on a retired read model: the one named to replace it
            # (current_read_model), else the default.
            read_model = current_read_model(node.llm_model)
            if read_model:
                return read_model, "predecessor"
            break
        return current_app.config["READ_DEFAULT_MODEL"], "default"
    kept = keeps_to_one_provider(user)
    provider = (kept_provider(user) if kept
                else glean_provider(anchor_node, user, chain=chain))
    if not provider:
        raise GleanModelUnavailable(provider)
    if may_choose_glean_model(user):
        choices = glean_choices(user)
        for node in chain.llm_replies():
            # The user's own earlier read only: a read made for someone
            # else higher up a public thread is not their choice.
            if (node.id not in chain.reads
                    or (node.human_owner_id or node.user_id) != user.id):
                continue
            # Also the user's read on a retired read model: the one named
            # to replace it (GPT-6 Sol → GPT-6.2 Sol, current_read_model).
            read_model = current_read_model(node.llm_model)
            if (read_model and model_provider(read_model) == provider
                    and read_model in choices):
                return read_model, "predecessor"
            break
    if kept:
        return kept_glean_model(provider), "provider_default"
    return glean_model_for_provider(provider), "provider_default"


def pick_model_for_generation(parent_node, user):
    """Pick the LLM model for an auto-generated (chat) response when the
    caller has not supplied an explicit model. See resolve_chat_model."""
    return resolve_chat_model(parent_node, user)[0]


def voice_turn_model(parent_node, user, sent_model=None):
    """The model of a Voice turn's reply (#784). A turn that continues a
    thread (*parent_node*: where the turn's entry or reply goes) runs on
    the thread's model, by the rule a Text reply follows when it names no
    model (resolve_chat_model): the model of the closest earlier chat
    reply Loore made for this user (never another member's reply or an
    imported one), kept to that reply's provider when the model is no
    longer offered (#487), else the account's model, else the server
    default. So the turn reads the thread's prompt cache, as a Text
    reply on that model would.

    *sent_model*, the model the client sent, is not used for such a
    turn: Voice has no model picker, and both apps send the account's
    model with every turn (the iPhone builds already installed too), so
    it names no choice for this thread. A new thread (*parent_node*
    None) runs on *sent_model*, else the account's model, else the
    default. Every Voice route asks here: streaming finalize, POST
    /voice and POST /voice/from-node."""
    if parent_node is None and sent_model:
        return sent_model
    return pick_model_for_generation(parent_node, user)


def reply_read_turn(parent, meta=None, parent_content=None, chain=None):
    """The turn a reply under *parent* will be in the completion task —
    "read", "read_again" or "chat" (ca_feed.ca_turn, the rule the task
    applies) — or None outside a read thread. *meta* is the new reply's
    tool_calls_meta ("Read further" marks its request there). The read
    prompt is found by key; a PoC-era prompt that carries {ca_tweets} in
    its own text (2026-09-13) only as the direct parent, whose
    *parent_content* the caller has decrypted anyway."""
    if parent is None:
        return None
    chain = chain or _Chain(parent)
    if not chain.nodes:
        return None
    ca_node = next((n for n in chain.nodes
                    if n.deleted_at is None
                    and chain.keys.get(n.id) in READ_PROMPT_KEYS), None)
    if ca_node is None and CA_TWEETS_PATTERN.search(parent_content or ""):
        ca_node = chain.nodes[0]
    if ca_node is None:
        return None
    requested = any(isinstance(m, dict) and m.get("name") == READ_FURTHER_MARKER
                    for m in (meta or ()))
    return ca_turn(list(reversed(chain.nodes)), ca_node, chain.nodes[0],
                   chain.rendered, requested=requested)


def reply_news_turn(parent, meta=None, chain=None):
    """The news glean's twin of reply_read_turn (NEWS_GLEAN_V1): "read",
    "read_again" or "chat" for a reply under *parent* in a thread with a
    news prompt (by key), by the same rule (ca_feed.ca_turn) over the
    thread's news replies; None outside a news thread. "Glean news" inside
    a news thread marks its request with NEWS_FURTHER_MARKER in *meta*."""
    from backend.utils.news_glean import (
        FURTHER_MARKERS, NEWS_PROMPT_KEY, NEWS_PROMPT_KEYS,
        WORLD_RISKS_PROMPT_KEY)
    if parent is None:
        return None
    chain = chain or _Chain(parent)
    source = next((FURTHER_MARKERS[m.get("name")] for m in (meta or ())
                   if isinstance(m, dict)
                   and m.get("name") in FURTHER_MARKERS), None)
    keys = ((WORLD_RISKS_PROMPT_KEY,) if source == "world_risks"
            else (NEWS_PROMPT_KEY,) if source == "news"
            else NEWS_PROMPT_KEYS)
    news_node = next((n for n in chain.nodes
                      if n.deleted_at is None
                      and chain.keys.get(n.id) in keys), None)
    if news_node is None:
        return None
    requested = source is not None
    return ca_turn(list(reversed(chain.nodes)), news_node, chain.nodes[0],
                   chain.news_rendered, requested=requested)


def read_only_model_refusal(model_id, parent_node=None, new_entry=False):
    """Why a reply may not run on *model_id* (a ReadOnlyModelRefused), or
    None: the check create_llm_placeholder makes, for the routes that
    write the user's entry before they ask for the placeholder, so they
    can refuse before anything is written. *parent_node* is where the
    route writes (None: a new thread). With *new_entry* the reply answers
    a new entry the route adds under *parent_node*: still a read while no
    read reply has answered the prompt, a chat turn after one. A model
    that is not active at all is left to create_llm_placeholder."""
    if is_chat_model(model_id) or not is_active_model(model_id):
        return None
    turn = reply_read_turn(parent_node)
    if new_entry and turn == "read_again":
        turn = "chat"
    if turn in ("read", "read_again"):
        return None
    return ReadOnlyModelRefused(model_id)


def reply_ai_usage(parent_node, user, chain=None, parent_content=None):
    """The ai_usage a new reply under *parent_node* starts with when the
    request names none (#362): the parent's, as everywhere, except that
    the Read's own nodes are looked through. Those are 'chat' by
    construction because they quote other people's tweets
    (ca_feed.FEED_AI_USAGE); that describes them, not what is written
    under them, and the tweets are kept off the training key per request
    anyway (llm_completion). The walk goes up from the parent and skips:

      - the read prompts (by key; a PoC-era prompt that carries
        {ca_tweets} in its own text only as the direct parent, whose
        *parent_content* the caller has decrypted anyway, as in
        reply_read_turn);
      - the read replies: the recommendation nodes that present the
        picks (_Chain.reads — a render, picks or a batch, a "Read
        further" marker, or an LLM reply directly under a read prompt).

    The first node left decides, whatever its value, whether the user
    wrote it or it is an LLM reply after the recommendation (those carry
    the thread's setting like any other reply, 2026-09-29). None left
    (the read is the thread's root): the user's default_ai_usage. The
    reply form (GET /nodes/<id>), Voice, Text mode and the streaming path
    all ask here, so they cannot drift apart.
    """
    default = getattr(user, "default_ai_usage", None) or "none"
    if parent_node is None:
        return default
    chain = chain or _Chain(parent_node)
    nodes = chain.nodes or [parent_node]
    prompts = {i for i, n in enumerate(nodes)
               if chain.keys.get(n.id) in READ_PROMPT_KEYS}
    if not prompts and CA_TWEETS_PATTERN.search(parent_content or ""):
        prompts = {0}
    # The news glean's prompts are 'chat' by construction too.
    from backend.utils.news_glean import NEWS_PROMPT_KEYS
    prompts |= {i for i, n in enumerate(nodes)
                if chain.keys.get(n.id) in NEWS_PROMPT_KEYS}
    for i, n in enumerate(nodes):
        if i in prompts or n.id in chain.reads:
            continue
        if (n.node_type == "llm"
                and getattr(n, "unlicensed_input", None) in INPUT_MARKS):
            # An AI reply written from posts fetched from X (#689), from
            # another person's writing in a shared thread, or from an
            # errand's pages, is Chat by construction: that describes it,
            # not the thread, so what is written under it takes the setting
            # above it.
            continue
        return n.ai_usage or default
    return default


def in_others_shared_thread(parent_node, user_id, chain=None):
    """A reply under *parent_node* for *user_id* would be written from
    someone else's shared thread (Circles): the chain holds another
    person's shared node the user reads, or *parent_node* is something
    the user wrote into such a thread (also after its entry closed)."""
    from backend.utils.privacy import audience_entry_owner, pointers_may_exist
    if parent_node is None or not pointers_may_exist():
        return False
    pointer = parent_node.audience_root_id
    if (pointer is not None and pointer != parent_node.id
            and audience_entry_owner(pointer) != user_id):
        return True
    chain = chain or _Chain(parent_node)
    if chain.foreign_shared(user_id) is not None:
        return True
    # What the user wrote for themselves in a thread Loore reads alone,
    # below an entry its writer took back: Loore still reads the thread
    # above that one (thread_only_part).
    if not any(n.audience_root_id is not None for n in chain.nodes):
        return False
    from backend.utils.circles import (
        entry_owner_id, reads_only_thread, reply_thread_entry)
    entry = reply_thread_entry(parent_node, user_id)
    return reads_only_thread(entry) and entry_owner_id(entry) != user_id


def account_allows_requests(user_or_id):
    """Whether the account (a User or its id) allows AI requests:
    privacy.account_allows_ai, read now. A missing account does not."""
    from backend.utils.privacy import account_allows_ai
    user = user_or_id
    if user_or_id is None or isinstance(user_or_id, int):
        user = db.session.get(User, user_or_id) if user_or_id else None
    return account_allows_ai(user)


def reply_refusal(parent_node, user_id, ai_usage=None, chain=None):
    """Why no reply may be generated under *parent_node* for *user_id*
    (an AIUsageRefused), or None when it may: a node the reply would send
    to the model is not AI-readable, or *ai_usage*, the setting the reply
    (or the entry a turn adds above it) would carry, is not. Every path
    that starts a reply asks here or goes through create_llm_placeholder,
    which does.

    An account whose Default AI usage is None gets no reply at all, also
    under entries it marked Chat or Train (Peter, 2026-12-14): scope
    "account", ACCOUNT_REFUSED_MESSAGE. The marks stay and apply again
    once the account allows AI.

    Circles: in someone else's shared thread a member's reply is made in
    the thread itself (circles.reply_thread_entry: *parent_node* is a
    node of the thread, and the member reads the thread now). The shared
    entry and *parent_node* must let AI read them (else refused, as in a
    private thread; the account of the entry's author at None counts as
    the entry at None, with the same answer); any other node set to None
    is left out of the prompt by the task instead of refusing the reply.
    The author's own replies in her thread follow the ordinary rule
    below."""
    if not account_allows_requests(user_id):
        return AIUsageRefused(ACCOUNT_REFUSED_MESSAGE, "account")
    if ai_usage is not None and ai_usage not in AI_ALLOWED:
        return AIUsageRefused()
    if parent_node is None:
        return None
    chain = chain or _Chain(parent_node)
    if in_others_shared_thread(parent_node, user_id, chain=chain):
        from backend.utils.circles import reply_thread_entry, thread_source
        from backend.utils.privacy import (
            can_user_access_node, node_owner_id, owners_without_ai)
        entry = reply_thread_entry(parent_node, user_id)
        if entry is None:
            source = thread_source(parent_node)
            there = source and db.session.get(Node, source.entry_id)
            closed = not (there and can_user_access_node(there, user_id))
            return AIUsageRefused(
                CIRCLE_CLOSED_MESSAGE if closed else CIRCLE_THREAD_MESSAGE,
                "thread")
        if (entry.ai_usage not in AI_ALLOWED
                or owners_without_ai({node_owner_id(entry)})):
            return AIUsageRefused(CIRCLE_ENTRY_NONE_MESSAGE)
        if parent_node.ai_usage not in AI_ALLOWED:
            return AIUsageRefused()
        # A thread Loore opened for two holds what Loore wrote about both:
        # the account of either keeps AI out of it.
        from backend.utils.thread_of_two import (
            ONE_KEEPS_AI_OUT, both_ids, is_opening)
        if is_opening(entry) and owners_without_ai(set(both_ids(entry.id))):
            return AIUsageRefused(ONE_KEEPS_AI_OUT)
        return None
    # Where Loore reads only the thread, only the thread is asked: an entry
    # above it that keeps AI out is not sent, so it refuses nothing.
    if thread_only_part(chain, parent_node, user_id).unreadable(
            user_id) is not None:
        return AIUsageRefused()
    return None


def thread_only_part(chain, parent_node, user_id):
    """*chain* cut to what an AI reply under *parent_node* for *user_id* is
    written from when it is in a thread where Loore reads only the thread
    (circles.LOORE_READS_THREAD); else *chain* as it is. An entry of the
    thread the user may not read (its writer took it back) is left out,
    and what is above it stays, as in the task."""
    from backend.utils.circles import (
        part_of_thread, reads_only_thread, reply_thread_entry,
        thread_only_chain)
    from backend.utils.privacy import reply_context_nodes
    entry = reply_thread_entry(parent_node, user_id)
    if not reads_only_thread(entry):
        return chain
    return chain.only(thread_only_chain(
        reply_context_nodes(
            parent_node, user_id, in_shared_thread=True,
            go_past=part_of_thread(parent_node.id, entry.id) or ()),
        entry.id))


# ── AI replies in shared threads (Peter, 2026-11-12) ─────────────────────
# "all AI replies in a public thread are private by default, autogenerate
# is off in public threads and circles and can't be turned on, and only
# the user can change an AI reply to that circle/public (after the reply
# being generated and the user supposedly having read it and decided it
# to share it)". Every AI reply is created private (create_llm_placeholder;
# a thread that is not shared is private all the way, so its replies were
# private anyway). Auto-generate asks shared_with_others about the node
# the reply would answer.
AUTO_GENERATE_OFF_CODE = "auto_generate_off"
AUTO_GENERATE_OFF_MESSAGE = (
    "Auto-generate is off in public and shared threads. Ask for a reply with LLM "
    "Response: it stays private until you change it.")


class AutoGenerateOff(Exception):
    """An automatic reply was asked for under a node other people can
    read (shared_with_others). HTTP callers answer 409 ``{"error",
    "code": "auto_generate_off"}``, or keep the entry they wrote and
    report the skipped reply as ``llm_error`` / ``llm_error_code``."""

    code = AUTO_GENERATE_OFF_CODE

    def __init__(self, message=AUTO_GENERATE_OFF_MESSAGE):
        super().__init__(message)
        self.message = message


def auto_generate_off_response(exc=None):
    """The 409 answer for a refused automatic reply."""
    from flask import jsonify
    exc = exc or AutoGenerateOff()
    return jsonify({"error": exc.message, "code": exc.code}), 409


def shared_with_others(node=None, privacy_level=None):
    """True when people other than its owner can read *node* (or a node
    created with *privacy_level*): its privacy is anything but private,
    i.e. public, or shared with circles. A reply asked for under such a
    node is in a shared thread, where Loore never replies by itself.

    This is the one test of "a shared thread" (auto_generate_refusal,
    the node pages' ``shared_thread`` flag). A sharing that does not
    show in the node's own privacy_level (a circle audience inherited
    from the entry a reply was written under) has to be added here.

    Circles shows every sharing in the level: a shared entry, a reply
    that joined its thread and the discussion shared with it are all
    "circles" (circles.set_audience, join_reply, share_thread_path), so
    they count. A node of a person's own Only-me branch in a shared
    thread (an AI reply they kept to themselves, a note under it) is
    private and read by nobody else: like a private branch under a
    public node, it is not shared."""
    level = privacy_level
    if node is not None:
        level = node.privacy_level
    return (level or "private") != "private"


def auto_generate_refusal(parent_node=None, privacy_level=None):
    """Why no automatic reply may be made under *parent_node* (or under a
    new entry created with *privacy_level*), as an AutoGenerateOff, or
    None. Asked by every path that replies without the user asking for
    that reply: the auto-generate flag of Text mode, uploads and
    recorded entries, and the clients' automatic request to
    POST /nodes/<id>/llm. A reply the user asks for (LLM Response,
    Voice, Glean) is not automatic."""
    if shared_with_others(parent_node, privacy_level):
        return AutoGenerateOff()
    return None


REPLY_IN_PROGRESS_CODE = "reply_in_progress"
REPLY_IN_PROGRESS_MESSAGE = (
    "This reply is still being written. You can change who sees it once "
    "it's done.")


def reply_in_progress(node):
    """True for an AI reply that is still being generated: its owner
    shares it only once it is written (Peter, 2026-11-12)."""
    return ((node.node_type == "llm" or bool(node.llm_model))
            and node.llm_task_status in ("pending", "processing"))


def voice_turn_refusal(user, parent_node=None, ai_usage=None):
    """Why a Voice turn may not start or get its reply (an AIUsageRefused
    carrying the Voice screen's message), or None. Voice mode exists to
    send what is said to a model, so a turn that could not get a reply is
    not started (Peter, 2026-10-01).

    - A fresh thread (no *parent_node*): the account's Default AI usage
      and the *ai_usage* the recording carries must both let AI read it
      ("account").
    - Continuing a thread: the reply rule under *parent_node*, with the
      ai_usage the turn's entry takes there (*ai_usage*, else
      reply_ai_usage): "thread" when a node above is not AI-readable,
      "account" when only the new entry would not be (a thread whose only
      nodes are a read takes the account's default; None was chosen for
      the recording, draft_settings.voice_turn_ai_usage), or when the
      account's Default AI usage is None (its reply could not be spoken:
      no new speech for such an account)."""
    if parent_node is None:
        if (getattr(user, "default_ai_usage", None) not in AI_ALLOWED
                or (ai_usage is not None and ai_usage not in AI_ALLOWED)):
            return AIUsageRefused(VOICE_REFUSED_ACCOUNT_MESSAGE, "account")
        return None
    chain = _Chain(parent_node)
    # Someone else's shared thread (Circles): no Voice session there. A
    # member asks for an AI reply in the thread itself, one at a time.
    if in_others_shared_thread(parent_node, user.id, chain=chain):
        return AIUsageRefused(CIRCLE_VOICE_MESSAGE, "thread")
    if chain.unreadable(user.id) is not None:
        return AIUsageRefused(VOICE_REFUSED_THREAD_MESSAGE, "thread")
    if (ai_usage or reply_ai_usage(parent_node, user, chain=chain)
            ) not in AI_ALLOWED:
        return AIUsageRefused(VOICE_REFUSED_ACCOUNT_MESSAGE, "account")
    # A Voice turn's reply is spoken, and an account set to None gets no
    # new speech (privacy.speech_allowed; Peter, 2026-12-14: "account ai
    # usage None means no AI requests go out"): no Voice turn either, also
    # in a thread whose entries are Chat.
    if getattr(user, "default_ai_usage", None) not in AI_ALLOWED:
        return AIUsageRefused(VOICE_REFUSED_ACCOUNT_MESSAGE, "account")
    return None


def _read_turn_model(parent, owner, model_id, chain, checked=False):
    """The model a read turn under *parent* runs on (#435): the read model
    the request named, when the owner may choose it (an admin or anyone
    who gleans, glean.may_choose_glean_model) and it is one of their
    choices (glean.glean_choices; Peter, 2026-12-21: an admin any read
    model, everyone else Luna or Haiku); otherwise the default,
    resolve_read_model for the owner. A model that is not among the
    choices is never run: the reply routes pass the thread's chat model
    when nothing was picked, so it is not refused here; the Glean routes
    refuse a picked one (routes/read.py). For an account that keeps to
    one provider, a model of the other provider counts only when the
    Glean routes passed it (*checked*: the person's own pick there); from
    any other route it is not a pick, and the account's default runs
    (glean.crosses_without_pick)."""
    from backend.utils.glean import (
        crosses_without_pick, glean_choices, may_choose_glean_model,
        model_provider,
    )
    # The choice holds only for a reply of the owner's own under a node of
    # their own: nobody picks a model for someone else's thread.
    owns_parent = owner is not None and (
        (parent.human_owner_id or parent.user_id) == owner.id)
    # A retired read model (a page opened before it was retired) counts
    # as the one named to replace it (current_read_model).
    named = current_read_model(model_id)
    if (owns_parent and named and may_choose_glean_model(owner)
            and named in glean_choices(owner)
            and not crosses_without_pick(owner, named, checked)):
        return named
    new_model_id = resolve_read_model(parent, chain=chain, user=owner)[0]
    if new_model_id != model_id:
        current_app.logger.info(
            "Reply under node %s is a read: model %s -> %s (provider %s)",
            parent.id, model_id, new_model_id, model_provider(new_model_id))
    return new_model_id


def _with_read_marker(meta, is_read_turn, live):
    """*meta* as a list, with the read turn's marker added: READ_LIVE_MARKER
    for a glean (always a live call, #435), READ_BATCH_MARKER for the
    admin's batch experiments (*live* False). Nothing for a reply that
    is not a read."""
    from backend.utils.glean import READ_BATCH_MARKER, READ_LIVE_MARKER
    meta = list(meta or [])
    if not is_read_turn:
        return meta
    marker = READ_LIVE_MARKER if live else READ_BATCH_MARKER
    if not any(isinstance(m, dict) and m.get("name") == marker for m in meta):
        meta.append({"name": marker})
    return meta


# ── A reply whose job can't be queued fails (#385) ───────────────────────
# A reply is saved first (its placeholder, committed) and its job queued
# second. When the queueing fails (the broker is unreachable, or the
# publish raises for another reason) no job exists, so the placeholder is
# marked failed at once: the pages and the app then show the failed reply
# the way they show any other (the toast, the Voice error sound, the
# LLM Response button to ask again) instead of "Thinking…" until their
# poll gives up. Written for the user; the exception goes to the log and
# Sentry, never into the message.
REPLY_NOT_QUEUED_MESSAGE = (
    "Loore couldn't start this reply. Please try again in a minute.")


def enqueue_reply_job(llm_node, dispatch, record_task_id=True):
    """Queue the generation job of *llm_node*, a reply already committed.
    *dispatch* queues it (``generate_llm_response.delay(...)`` or
    ``.apply_async(...)``) and returns its AsyncResult; with
    *record_task_id* its id is saved on the node. Returns the task id, or
    None when the job could not be queued: then the node is marked failed
    with REPLY_NOT_QUEUED_MESSAGE (a TTS job it waited for too), committed,
    and the exception is logged as an error, which reaches Sentry. Every
    path that saves a reply and then queues its job goes through here."""
    from backend.utils.error_privacy import describe_exception
    try:
        result = dispatch()
    except Exception as e:  # noqa: BLE001 - any failure leaves no job
        current_app.logger.exception(
            "Could not queue the reply job for node %s: %s",
            llm_node.id, describe_exception(e))
        llm_node.llm_task_status = "failed"
        llm_node.llm_task_error = REPLY_NOT_QUEUED_MESSAGE
        # The Voice finalize marks the reply's audio pending before the
        # job is queued (the job makes it): none is coming now.
        if llm_node.tts_task_status == "pending":
            llm_node.tts_task_status = "failed"
        db.session.commit()
        return None
    task_id = result.id
    if record_task_id:
        llm_node.llm_task_id = task_id
        db.session.commit()
    return task_id


# ── Replies one account has waiting or being written ─────────────────────
# Every account's replies wait in the same queue for the same few workers,
# so one account may have at most MAX_REPLIES_IN_PROGRESS of its own
# waiting or being written; a new one past it is refused before anything
# is written (create_llm_placeholder). Counted under the account's
# replies lock, so two requests at once cannot both pass.
#
# INTRODUCED HEURISTIC: 20. Real use stays well below it: a reply in each
# of a few threads open at once (web tabs and the iPhone), a Voice turn, a
# Glean, and the replies of the audio files being uploaded (at most
# recording_limits.MAX_UPLOADS_IN_PROGRESS, 5) come to about ten at the
# very most; 20 is twice that. A reply that is a step of another (the
# continuation after a tool call) replaces that reply in the count.
MAX_REPLIES_IN_PROGRESS = 20
# A reply counts for this long after it was asked for: the reply task's
# hard time limit (celery_app.TASK_TIME_LIMIT, one hour). A reply left
# waiting by a worker that stopped does not hold the account longer.
REPLY_COUNTS_FOR_SECONDS = 3600
# The first key of the two-key advisory lock: a fixed number naming "an
# account's new replies", distinct from utils/todo_lock (477001) and
# utils/recording_limits (694001).
_REPLIES_LOCK_NAMESPACE = 731001

TOO_MANY_REPLIES_CODE = "too_many_replies"
TOO_MANY_REPLIES_MESSAGE = (
    "Several of your AI replies are still being written. Wait for one of "
    "them to finish, then ask again.")
TOO_MANY_REPLIES_ENTRY_MESSAGE = (
    "Your entry is saved. Loore didn't reply because several of your AI "
    "replies are still being written. Ask again once one of them is done.")
TOO_MANY_REPLIES_RECORDING_MESSAGE = (
    "Your recording is saved. Loore didn't reply because several of your "
    "AI replies are still being written. Ask again once one of them is "
    "done.")


class TooManyReplies(Exception):
    """The account already has MAX_REPLIES_IN_PROGRESS replies waiting or
    being written. Raised by create_llm_placeholder before the reply is
    written. HTTP callers answer 429 ``{"error", "code":
    "too_many_replies"}`` (too_many_replies_response; backend/__init__.py
    registers the same answer for a route that lets it escape), or keep
    the entry they wrote and report the skipped reply as ``llm_error`` /
    ``llm_error_code`` (thread_size.reply_skipped_fields)."""

    code = TOO_MANY_REPLIES_CODE
    message = TOO_MANY_REPLIES_MESSAGE
    entry_message = TOO_MANY_REPLIES_ENTRY_MESSAGE
    recording_message = TOO_MANY_REPLIES_RECORDING_MESSAGE

    def __init__(self):
        super().__init__(self.message)


def too_many_replies_response(exc=None):
    """The 429 answer for a refused reply."""
    from flask import jsonify
    exc = exc or TooManyReplies()
    return jsonify({"error": exc.message, "code": exc.code}), 429


def replies_in_progress(user_id, now=None):
    """How many replies of the account are waiting or being written,
    asked for within REPLY_COUNTS_FOR_SECONDS. The admin's Batch API reads
    (READ_BATCH_MARKER) are left out: they wait for the provider's batch
    for hours and take no worker meanwhile."""
    from datetime import datetime, timedelta
    from backend.utils.glean import READ_BATCH_MARKER
    since = (now or datetime.utcnow()) - timedelta(
        seconds=REPLY_COUNTS_FOR_SECONDS)
    return Node.query.filter(
        Node.human_owner_id == user_id,
        Node.node_type == "llm",
        Node.llm_task_status.in_(("pending", "processing")),
        Node.created_at >= since,
        db.or_(Node.tool_calls_meta.is_(None),
               ~Node.tool_calls_meta.contains(f'"{READ_BATCH_MARKER}"',
                                              autoescape=True)),
    ).count()


def _lock_new_replies(user_id):
    """Take the account's replies lock for the rest of the current
    transaction (a PostgreSQL advisory lock keyed on the user, as
    utils/todo_lock): the commit or rollback releases it, also when a
    worker dies. Its holder only counts, inserts and commits, so it waits
    for nothing else and is held for milliseconds; no wait limit is set
    (a lock timeout would end the caller's transaction, and the entry a
    route keeps with it). Other databases (SQLite in the tests) take no
    lock; the count still runs."""
    from sqlalchemy import text
    if db.session.get_bind().dialect.name != "postgresql":
        return
    db.session.execute(
        text("SELECT pg_advisory_xact_lock(:namespace, :user_id)"),
        {"namespace": _REPLIES_LOCK_NAMESPACE, "user_id": int(user_id)})


def create_llm_placeholder(parent_node_id, model_id, human_owner_id,
                           ai_usage="chat",
                           placeholder_text="[LLM response generation pending...]",
                           enqueue=True, source_mode=None, meta=None,
                           client=None, read_live=True,
                           read_model_checked=False, dek=None,
                           before_commit=None):
    """Create an LLM placeholder node, optionally enqueue generation task.

    Returns (llm_node, task_id) -- task_id is None if enqueue=False, and
    when the job could not be queued: the node is then already marked
    failed (enqueue_reply_job, #385).

    The reply is created private, in every thread: only its owner reads
    it until they change its privacy (Peter, 2026-11-12, "all AI replies
    in a public thread are private by default"). A thread that is private
    all the way gave its replies private anyway.
    *meta* seeds the node's tool_calls_meta (a list of entries) in the
    same commit that creates it, so a marker the task reads (the read
    thread's "_read", routes/read.py) is there before the task can start.

    A reply that is a read (a glean, #435) is a live call: the task sends
    a read through the Batch API only when *read_live* is False (the
    admin's /read/start experiments), which marks it READ_BATCH_MARKER; a
    glean gets READ_LIVE_MARKER, which the pages show as "Gleaning". It
    runs on the read model the owner named when they may choose
    one (an admin or anyone who gleans; another provider's too), else on
    the glean model set for their provider (_read_turn_model).
    *read_model_checked*: the Glean routes resolved *model_id* by the
    Glean rules already (routes/read._resolve_model: the account's
    default, or the person's own pick), so a pick of the other provider
    by an account that keeps to one provider runs as picked; from any
    other route such a model is not a pick (glean.crosses_without_pick).

    *before_commit* is called with the node (which has its id) right before
    the commit that creates it, for what must be stored with it.

    *client* ('ios' / 'web', utils/client_platform) is the app the user
    is talking from. It defaults to the current request's; a caller with
    no request (the Voice finalize task) passes the one its request
    recorded. A known client is stamped on the node (CLIENT_MARKER): a
    GitHub issue the turn files gets it as its platform label.

    *dek*: a data key to encrypt the reply's text with (Node.set_content);
    a live call's entries and replies share one.

    Raises UserExportValidationError if the parent node's content
    contains a {user_export} placeholder with unrecognized param keys.
    Validation runs BEFORE any DB writes so a misconfigured placeholder
    never produces an orphan LLM node and never incurs LLM API spend.

    Raises AIUsageRefused, also before any write, when a node the reply
    would send to the model, or the reply's own *ai_usage*, is not
    AI-readable (reply_refusal).

    Raises ReadOnlyModelRefused, also before any write, when a reply that
    is not a read asks for a read-only model ("chat": False).

    Raises SubscriptionRequired, also before any write, while payments
    are on and the owner has no AI replies (utils/subscriptions).

    Raises ThreadTooLong (utils/thread_size), also before any write, when
    the reply's prompt would be over THREAD_PROMPT_TOKEN_LIMIT (#648).

    Raises TooManyReplies, also before the reply is written, when the
    account already has MAX_REPLIES_IN_PROGRESS replies waiting or being
    written. The account's replies lock it takes is held until the
    caller's transaction ends.
    """
    # Spend-cap guard: a blocked user must never get an LLM placeholder node
    # (and never incur generation spend). Raised before any DB write so no
    # orphan node is created; HTTP callers surface it as a 402 → banner via
    # the SpendCapExceeded error handler. This is the single chokepoint for
    # every placeholder-creating path (textmode, converse, voice, replies).
    from backend.utils.spend import SpendCapExceeded, user_is_capped
    if user_is_capped(human_owner_id):
        raise SpendCapExceeded()
    # The Beta's rules on (#438; payments on, or before the payment
    # provider is live): no reply for an account without AI replies (no
    # subscription, or one that ended), also before any write. Off: a
    # no-op without a query.
    from backend.utils.subscriptions import beta_rules_apply, check_ai_replies
    if beta_rules_apply():
        # With the parent: the first reflection of an account whose free
        # period has not started gets its replies, within its limit (#849),
        # on the model the thread's own rule gives it, never another one
        # named in the request.
        owner = db.session.get(User, human_owner_id)
        check_ai_replies(owner, parent_id=parent_node_id)
        from backend.utils import free_period
        if (owner is not None and not owner.on_paid_plan
                and not getattr(owner, "is_admin", False)
                and free_period.before_start(owner)
                and model_id != free_period.reflection_model(
                    owner, parent_node_id)):
            from backend.utils.subscriptions import SubscriptionRequired
            raise SubscriptionRequired(owner)

    # Race A guard: lock the parent row and reject if soft-deleted. The
    # locking is what closes the create-vs-soft-delete race under READ
    # COMMITTED — a plain SELECT-then-INSERT can't see the concurrent
    # deleted_at UPDATE in time. See backend/utils/node_deletion.py.
    from backend.utils.node_deletion import ParentDeletedError, lock_node
    parent = lock_node(parent_node_id)
    if parent is None:
        raise ParentDeletedError("Parent node not found")
    if parent.deleted_at is not None:
        raise ParentDeletedError("Parent node has been deleted")

    # No reply where AI may not read: the thread the task would send (the
    # parent and what is above it) and the reply itself. Before anything
    # is decrypted or written.
    chain = _Chain(parent)
    # Circles: a reply under a node of a shared thread is a reply in
    # that thread. Asked for in someone else's thread it is written from
    # other people's entries: 'chat' at most, whatever the caller passed.
    from backend.utils.circles import reply_thread_entry
    thread_entry = reply_thread_entry(parent, human_owner_id)
    if thread_entry is not None and in_others_shared_thread(
            parent, human_owner_id, chain=chain):
        ai_usage = circle_reply_ai_usage(User.query.get(human_owner_id))
    refused = reply_refusal(parent, human_owner_id, ai_usage, chain=chain)
    if refused is not None:
        raise refused

    # Pre-flight: validate any {user_export} placeholders in the parent's
    # content. Misconfigured placeholders previously fell back silently
    # to "no token cap" and cost real $$$ on a single request.
    parent_content = parent.get_content()
    validate_user_export_placeholders(
        parent_content, user_id=human_owner_id,
    )
    owner = User.query.get(human_owner_id)
    # {ca_tweets} in the parent: a glean's own read prompt for a user who
    # gleans, anything for an admin (#435). Then its options: only admins
    # may change the window or scope (check_ca_tweets_options), checked
    # before the admin's range so a non-admin is told the rule that
    # applies to them. The completion task checks the placeholder it
    # runs again, wherever in the thread it sits.
    from backend.utils.glean import is_glean_prompt_node
    check_ca_tweets_access(
        parent_content, owner,
        from_read_prompt=is_glean_prompt_node(parent, owner))
    check_ca_tweets_options(parent_content, owner)
    validate_ca_tweets_placeholders(
        parent_content, user_id=human_owner_id,
    )
    # {news_items} (NEWS_GLEAN_V1): only for a user who may glean news,
    # from the news prompt "Glean news" attached (an admin anywhere), and
    # only with a valid window. The task checks the placeholder it runs
    # again, wherever in the thread it sits.
    from backend.utils.news_glean import check_news_items, is_news_prompt_node
    check_news_items(parent_content, owner,
                     from_news_prompt=is_news_prompt_node(parent, owner))
    # Plan gate: an uncapped export in the parent entry is refused here
    # for non-Pro users, before any node exists. A placeholder inherited
    # from an older message or the thread's system prompt is caught by
    # the same rule inside generate_llm_response, where the chain is
    # already decrypted (re-decrypting every ancestor here would add a
    # KMS unwrap per node per turn).
    check_user_export_plan(
        parent_content,
        unrestricted_allowed=bool(owner and owner.has_unrestricted_export),
        user_id=human_owner_id,
    )

    # The model the reply will actually run on (#355). A read runs only on
    # a read model: the read routes validate the one they are given, and
    # this catches a read reached another way (a reply asked for under a
    # read prompt or read reply from a picker that offers every model, an
    # auto-generated reply under a note typed below the prompt) by the
    # task's own rule (ca_feed.ca_turn). Any other reply never runs on a
    # deprecated or read-only model. A read-only one (an old tab, a client
    # whose picker does not filter on "chat", a direct call) is refused
    # with ReadOnlyModelRefused, before any write: moving the reply to the
    # chat default could move it to another provider, which is never
    # acceptable (Peter, 2026-10-02). A deprecated one (a preference saved
    # before the deprecation, a page opened before it, a stored session's
    # model) is replaced with a model of its own provider (#418, #487):
    # the thread's or the user's own model of that provider, else the
    # provider's default (same_provider_chat_model). Only an id whose
    # provider can't be told at all keeps the chat default.
    # This is the one place that knows the turn, so the routes that only
    # check that the model exists stay right for a read turn they carry;
    # routes that write the user's entry first ask read_only_model_refusal
    # before writing.
    turn = reply_read_turn(parent, meta, parent_content, chain=chain)
    # A news glean's read (NEWS_GLEAN_V1) is a read too: on the read model
    # Glean would use, live, 'chat'. Its turn decides where it is a read;
    # elsewhere the tweets' turn stands as before.
    news_turn = reply_news_turn(parent, meta, chain=chain)
    if news_turn in ("read", "read_again"):
        turn = news_turn
    is_read_turn = turn in ("read", "read_again")
    from backend.utils.circles import (
        GLEAN_IN_THREAD_MESSAGE, reads_only_thread, record_written_with)
    thread_only = reads_only_thread(thread_entry)
    if thread_only and is_read_turn:
        # "Loore reads only this thread" has no exceptions.
        raise AIUsageRefused(GLEAN_IN_THREAD_MESSAGE, "thread")
    if is_read_turn:
        model_id = _read_turn_model(parent, owner, model_id, chain,
                                    checked=read_model_checked)
    elif is_active_model(model_id) and not is_chat_model(model_id):
        raise ReadOnlyModelRefused(model_id)
    elif not is_chat_model(model_id):
        resolved = resolve_chat_model(parent, owner, chain=chain)[0]
        new_model_id = same_provider_chat_model(
            model_id, resolved, effective_preferred_model(owner)) or resolved
        current_app.logger.info(
            "Reply under node %s: model %s is not offered -> %s",
            parent.id, model_id, new_model_id)
        model_id = new_model_id
    # The Read's own recommendation reply (a read or a read further,
    # whichever way it was asked for) presents the picks, quoting the
    # tweets verbatim: it is 'chat' by construction, like the read
    # routes stamp it. A chat turn after it takes the thread's setting
    # like any other reply (#362, 2026-09-29): the tweets it re-sends
    # are kept off the training key per call (llm_completion). 'none'
    # never gets here (reply_refusal above).
    if turn in ("read", "read_again") and ai_usage == "train":
        ai_usage = FEED_AI_USAGE

    # A thread whose next prompt would be over the limit gets no reply
    # (#648; Peter, 2026-11-12), before anything is written. The measure
    # reads no content (utils/thread_size); the task measures the
    # assembled prompt again before its first call. Not for a read (#717):
    # the task fits the day's tweets to the room its own prompt leaves and
    # refuses only when the thread leaves none. This estimate holds none
    # of those tweets but the agentic prompt a read leaves out, and a
    # refusal recorded for a read before #717 counted a whole day.
    if not is_read_turn:
        from backend.utils.thread_size import thread_length_refusal
        too_long = thread_length_refusal(
            parent, human_owner_id, model_id, user=owner,
            chain=(thread_only_part(chain, parent, human_owner_id)
                   if thread_only else chain))
        if too_long is not None:
            raise too_long

    # At most MAX_REPLIES_IN_PROGRESS replies of the account waiting or
    # being written, counted under its replies lock (held to the commit
    # below), so a burst of requests on many threads cannot all pass.
    # Taken last, after everything that may wait on the network above.
    _lock_new_replies(human_owner_id)
    if replies_in_progress(human_owner_id) >= MAX_REPLIES_IN_PROGRESS:
        raise TooManyReplies()

    llm_user = User.query.filter_by(username=model_id).first()
    if not llm_user:
        llm_user = User(twitter_id=f"llm-{model_id}", username=model_id)
        db.session.add(llm_user)
        db.session.flush()

    from backend.utils.tokens import approximate_token_count

    llm_node = Node(
        user_id=llm_user.id,
        parent_id=parent_node_id,
        human_owner_id=human_owner_id,
        node_type="llm",
        llm_model=model_id,
        llm_task_status="pending",
        # Private at creation in every thread (Peter, 2026-11-12).
        privacy_level="private",
        ai_usage=ai_usage,
        token_count=approximate_token_count(placeholder_text),
    )
    if thread_entry is not None:
        # Circles: the reply joins the thread (its pointer), whoever of
        # the thread's people asked for it and on whichever path. Private
        # like every new AI reply, it is read by its requester alone, and
        # closed and deleted with their access to the entry, until they
        # share it with the thread (Peter, 2026-11-12).
        from backend.utils.circles import join_ai_reply
        join_ai_reply(llm_node, thread_entry)
        # What it is written from is settled now: a thread opened up a
        # second later does not widen it (circles.reply_reads_only_thread).
        record_written_with(llm_node, thread_only=thread_only)
    llm_node.set_content(placeholder_text, dek=dek)
    meta = _with_read_marker(meta, is_read_turn, read_live)
    client = client or request_client()
    if client:
        meta.append({"name": CLIENT_MARKER, "client": client})
    if meta:
        llm_node.tool_calls_meta = json.dumps(meta)
    db.session.add(llm_node)
    if before_commit is not None:
        db.session.flush()
        before_commit(llm_node)
    db.session.commit()

    task_id = None
    if enqueue:
        from backend.tasks.llm_completion import generate_llm_response
        task_id = enqueue_reply_job(
            llm_node, lambda: generate_llm_response.delay(
                parent_node_id, llm_node.id, model_id, human_owner_id,
                source_mode=source_mode,
            ))

    return llm_node, task_id
