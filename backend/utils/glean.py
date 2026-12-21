"""Glean (#435): who gleans, which threads offer the Glean button, and
which model a glean runs on.

Glean is the Community Archive read (utils/ca_feed.py) under its user-facing
name: Loore reads the latest day of the archive against what the user
said in a thread, their profile and their intentions, and shows the few
tweets worth their time. Internally it keeps the read's names (routes
under /api/read, the 'read' / 'read_thread' prompts, FeedPick kind
'read').

Who sees it (Peter, 2026-10-09):
  - the rollout gate (placeholders.ca_tweets_allowed: admins,
    GLEAN_FOR_ALL, GLEAN_USER_IDS), and on top of it
  - the user's own switch in Account settings (User.glean_enabled). An
    explicit choice wins; without one it is on for an account with
    Community Archive or X data — it arrived with it, or connected X
    later through Account — and off for everyone else. While
    NEWS_GLEAN_FOR_ALL (or WORLD_RISKS_FOR_ALL, with a Sentinel sign-in)
    offers a source that needs no X data, it is on for every account in
    the gate (Peter, 2026-12-16; glean_default_on).
  A user with Glean off sees no Glean card and no Glean button anywhere.

Where the button is: a thread started from the Glean card carries
started_from = "glean" on its root node; every turn of it offers the
Glean button (text: next to LLM Response; voice: under the record
button once a message is recorded). Any other thread offers "Glean for
this reflection" in the entry's menu instead.

A glean is always a live call, never the Batch API: the completion task
sends a read through the Batch API only when its placeholder carries
READ_BATCH_MARKER, which only the admin's experiments set (/read/start,
a batch rerun). Every other read turn is live, whatever else its node
says (READ_LIVE_MARKER only labels a glean while it runs). By default it runs on the
glean model set for the provider the user's chat model is from
(GLEAN_MODEL_ANTHROPIC / GLEAN_MODEL_OPENAI). During Glean's testing both
are GPT-5.6 Luna, also for Anthropic users (Peter, 2026-10-14); the
per-provider settings remain for later.

An account that answered the both-providers question with "keep to one"
(kept_provider) gleans by default on its provider's model (Peter,
2026-12-21): Haiku 5.5 for Anthropic, GPT-5.6 Luna for OpenAI
(GLEAN_MODEL_<PROVIDER>_ONLY, kept_glean_model). Who may pick which model
(glean_choices): an admin every read model; everyone else, an account
kept to one provider too, Luna or Haiku, named without versions
(glean_labels). The pick is per run; nothing stores it. The server
refuses any other model (routes/read.py) and never runs one
(llm_nodes._read_turn_model).
"""
from flask import current_app

GLEAN_ENTRY = "glean"

# The node meta entry of a glean's reply (create_llm_placeholder adds it to
# every read turn but the admin's batch experiments): the pages use it to
# show a pending reply as "Gleaning". The task does not read it.
READ_LIVE_MARKER = "_live"

# The node meta entry that sends a read through the Batch API: only the
# admin's experiments set it (/read/start, the batch rerun). A read
# without it is a live call (#435: a glean is always live; the user
# waits for it).
READ_BATCH_MARKER = "_read_batch"

# ExternalItem sources that are the user's own X / Community Archive data
# (saved tweets: an archive import, X bookmarks or likes). A Glean pick's
# row (read_pick) is not: Glean made it.
X_DATA_SOURCES = ("community_archive", "twitter_bookmark", "twitter_like")

# The config key of each provider's glean model.
GLEAN_MODEL_KEYS = {
    "anthropic": "GLEAN_MODEL_ANTHROPIC",
    "openai": "GLEAN_MODEL_OPENAI",
}
# The config key of the default glean model of an account that keeps to
# one provider (Peter, 2026-12-21), by that provider. Together they are
# the choices of everyone who is not an admin (glean_choices).
GLEAN_ONLY_MODEL_KEYS = {
    "anthropic": "GLEAN_MODEL_ANTHROPIC_ONLY",
    "openai": "GLEAN_MODEL_OPENAI_ONLY",
}
PROVIDER_NAMES = {"anthropic": "Anthropic", "openai": "OpenAI"}


def provider_name(provider):
    return PROVIDER_NAMES.get(provider, provider or "unknown")


class GleanModelUnavailable(ValueError):
    """No glean model is configured for the user's provider. Never
    answered with a model Loore picks in its place (READ_DEFAULT_MODEL,
    another provider's setting)."""

    def __init__(self, provider):
        self.provider = provider
        super().__init__(
            f"Glean is not available for {provider_name(provider)} "
            "models yet.")


def glean_allowed(user):
    """The rollout gate (see placeholders.ca_tweets_allowed)."""
    from backend.utils.placeholders import ca_tweets_allowed
    return ca_tweets_allowed(user)


def has_x_or_archive_data(user):
    """Whether the account holds Community Archive or X data: it signed up
    with X or connected X in Account (twitter_id), connected X for the
    bookmark sync (ExternalAccount), was pre-filled from the Community
    Archive or the X API (prefilled_handle; the prefilled tweets are
    nodes with origin 'twitter'), uploaded its own X archive (origin
    'twitter'), or saved tweets as references. Cheapest checks first;
    the queries are EXISTS on indexed user columns."""
    if user is None:
        return False
    if getattr(user, "twitter_id", None) or getattr(user, "prefilled_handle", None):
        return True
    from backend.extensions import db
    from backend.models import ExternalAccount, ExternalItem, Node
    uid = user.id
    if db.session.query(
            ExternalAccount.query.filter_by(user_id=uid, provider="twitter")
            .exists()).scalar():
        return True
    if db.session.query(
            Node.query.filter(Node.user_id == uid, Node.origin == "twitter")
            .exists()).scalar():
        return True
    return bool(db.session.query(
        ExternalItem.query.filter(ExternalItem.user_id == uid,
                                  ExternalItem.source.in_(X_DATA_SOURCES))
        .exists()).scalar())


def glean_default_on(user):
    """The switch's value while the user has not chosen (Peter,
    2026-10-09): on with Community Archive or X data, off without. Read
    live, so connecting X later turns it on. While NEWS_GLEAN_FOR_ALL or
    WORLD_RISKS_FOR_ALL offers a source that needs no X data
    (news_glean.for_all_offers_a_source), on for everyone: Glean then
    has something to read for an account without X data too (Peter,
    2026-12-16: News and World risks open to everyone). People stays
    ticked by default only with X data (glean_sources.default_ticked)."""
    from backend.utils.news_glean import for_all_offers_a_source
    if for_all_offers_a_source(current_app.config):
        return True
    return has_x_or_archive_data(user)


def glean_enabled(user):
    """Whether *user* gleans: inside the gate, and their switch is on —
    their explicit choice, else the default."""
    if not glean_allowed(user):
        return False
    choice = getattr(user, "glean_enabled", None)
    if choice is not None:
        return bool(choice)
    return glean_default_on(user)


def may_choose_glean_model(user):
    """Whether *user* may name the model a glean runs on: an admin, or
    anyone who gleans. Which models they may name is glean_choices
    (Peter, 2026-12-21: an admin every read model, everyone else Luna or
    Haiku).
    Loore's default is resolve_read_model's. Only under the user's own
    node (llm_nodes._read_turn_model)."""
    if user is None:
        return False
    if getattr(user, "is_admin", False) is True:
        return True
    return glean_enabled(user)


def is_glean_prompt_node(node, user):
    """A read prompt node as a glean attaches it FOR *user*: the user's
    own node, keyed as a read prompt, still linked to the user's own read
    prompt version that Loore wrote (from the file default). A per-thread
    edit removes the link and makes the text the user's own; a saved user
    version is the user's text too; another user's prompt node is theirs.
    None of those is this user's Glean prompt. Fails closed: no node, no
    user, no link or an unknown version is not one."""
    from backend.utils.ca_feed import READ_PROMPT_KEYS
    user_id = getattr(user, "id", None)
    if node is None or user_id is None:
        return False
    if (node.human_owner_id or node.user_id) != user_id:
        return False
    if node.get_prompt_key() not in READ_PROMPT_KEYS:
        return False
    prompt = node.get_artifact("prompt")
    return (prompt is not None
            and prompt.user_id == user_id
            and prompt.prompt_key in READ_PROMPT_KEYS
            and prompt.generated_by == "default")


def read_turn_allowed(user, ca_node):
    """Whether the completion task may run a read for *user* whose
    {ca_tweets} sits on *ca_node*: an admin always (the PoC's
    experiments); anyone else only from their own read prompt as a glean
    attaches it (is_glean_prompt_node), and only while they glean.
    Checked on the EFFECTIVE placeholder, which can sit higher up the
    thread than the parent the reply's pre-flight sees (#435 review)."""
    if user is None:
        return False
    if getattr(user, "is_admin", False):
        return True
    return is_glean_prompt_node(ca_node, user) and glean_enabled(user)


def own_read_prompt_above(node, user, include_poc=False):
    """Whether *node* or an alive ancestor is a read prompt of *user*'s
    own: only then may a glean continue that thread's read ("glean
    again"); a read prompt someone else attached higher up a public
    thread is never reused. *include_poc* (admins) also counts the
    2026-09-13 PoC shape, {ca_tweets} typed into the user's own node.
    Walks the chain (one lookup per level; the PoC check decrypts)."""
    from backend.utils.ca_feed import READ_PROMPT_KEYS
    from backend.utils.placeholders import CA_TWEETS_PATTERN
    user_id = getattr(user, "id", None)
    seen = set()
    current = node
    while (user_id is not None and current is not None
           and current.id not in seen):
        seen.add(current.id)
        if (current.deleted_at is None
                and (current.human_owner_id or current.user_id) == user_id):
            if current.get_prompt_key() in READ_PROMPT_KEYS:
                return True
            if include_poc and CA_TWEETS_PATTERN.search(
                    current.get_content() or ""):
                return True
        current = current.parent
    return False


def glean_user_fields(user):
    """The current-user payload's Glean fields. available = inside the
    gate (Account shows the switch); enabled = the switch's effective
    value (every Glean card and button keys off it)."""
    allowed = glean_allowed(user)
    return {
        "glean_available": allowed,
        "glean_enabled": bool(allowed and glean_enabled(user)),
    }


def stamp_glean_entry(root, user, entry):
    """Mark *root*, a new thread's root, as started from the Glean card
    when the request said so (*entry* == "glean") and the user gleans.
    Returns whether it did. The caller commits."""
    if root is None or entry != GLEAN_ENTRY or not glean_enabled(user):
        return False
    root.started_from = GLEAN_ENTRY
    return True


def thread_root(node):
    """The root of *node*'s thread (walks up; one lookup per level)."""
    current = node
    seen = set()
    while current is not None and current.parent_id is not None \
            and current.id not in seen:
        seen.add(current.id)
        current = current.parent
    return current


def is_glean_root(root):
    return (root is not None and root.parent_id is None
            and root.started_from == GLEAN_ENTRY)


def is_glean_thread(node):
    """Whether *node*'s thread was started from the Glean card."""
    return is_glean_root(thread_root(node))


def is_gleaning(node):
    """An LLM node that is (or is becoming) a glean's reply: a read reply
    (ca_feed.is_read_reply: a render, picks or a batch), one marked live
    or glean-again, or one directly under a read prompt — so a pending or
    failed glean counts too."""
    from backend.utils.ca_feed import (
        READ_FURTHER_MARKER, READ_PROMPT_KEYS, is_read_reply,
    )
    if node is None or not (node.node_type == "llm" or node.llm_model):
        return False
    if is_read_reply(node):
        return True
    from backend.utils.tool_record import entry_names
    if entry_names(node) & {READ_LIVE_MARKER, READ_FURTHER_MARKER}:
        return True
    parent = node.parent
    return parent is not None and parent.get_prompt_key() in READ_PROMPT_KEYS


def model_provider(model_id):
    cfg = current_app.config.get("SUPPORTED_MODELS", {}).get(model_id) or {}
    return cfg.get("provider")


def glean_model_for_provider(provider):
    """The configured glean model of *provider* (GLEAN_MODEL_ANTHROPIC /
    GLEAN_MODEL_OPENAI), when it is an active read model. It may be
    another provider's model: during Glean's testing both settings
    default to GPT-5.6 Luna (Peter, 2026-10-14). Raises
    GleanModelUnavailable otherwise: no other default is ever used in
    its place."""
    key = GLEAN_MODEL_KEYS.get(provider)
    model_id = current_app.config.get(key) if key else None
    cfg = current_app.config.get("SUPPORTED_MODELS", {}).get(model_id) or {}
    if (not model_id or not cfg.get("read") or cfg.get("deprecated")
            or not cfg.get("provider")):
        raise GleanModelUnavailable(provider)
    return model_id


# ── Accounts kept to one provider, and the picker (Peter, 2026-12-21) ────
# "We should make Haiku the Glean default model for users who want only
# Ant. [...] I'd like to keep that [the many models] for admins (just
# me). Everyone else should have only Luna, or Haiku without model
# numbers displayed."

def keeps_to_one_provider(user):
    """Whether *user* answered the both-providers question with "keep to
    one" (profile_providers.both_providers_answer False). Never answered
    is "we don't know", not "no": such an account is not kept."""
    from backend.utils.profile_providers import both_providers_answer
    return user is not None and both_providers_answer(user) is False


def kept_provider(user):
    """The provider an account that keeps to one provider keeps to: the
    provider of its own model (profile_providers.profile_provider), the
    one the question named. None for an account that is not kept, and
    for a kept account whose provider cannot be told (its Glean is then
    refused, resolve_read_model, never sent to a guess)."""
    if not keeps_to_one_provider(user):
        return None
    from backend.utils.profile_providers import profile_provider
    provider = profile_provider(user)
    return provider if provider in GLEAN_ONLY_MODEL_KEYS else None


def _active_read_model(model_id, provider=None):
    cfg = current_app.config.get("SUPPORTED_MODELS", {}).get(model_id) or {}
    return bool(model_id and cfg.get("read") and not cfg.get("deprecated")
                and cfg.get("provider")
                and (provider is None or cfg.get("provider") == provider))


def kept_glean_model(provider):
    """The default glean model of an account that keeps to *provider*
    (GLEAN_MODEL_ANTHROPIC_ONLY: Haiku 5.5; GLEAN_MODEL_OPENAI_ONLY:
    GPT-5.6 Luna), when it is an active read model of that same provider.
    Raises GleanModelUnavailable otherwise: never another provider's
    model in its place."""
    key = GLEAN_ONLY_MODEL_KEYS.get(provider)
    model_id = current_app.config.get(key) if key else None
    if not _active_read_model(model_id, provider):
        raise GleanModelUnavailable(provider)
    return model_id


def crosses_without_pick(user, model_id, picked):
    """Whether *model_id*, named for a glean of *user*, would take an
    account that keeps to one provider to the other provider without the
    person having picked it (*picked*: the request says the picker was
    used, ``model_picked``). Loore itself never sends such an account's
    writing to the provider it refused; only the person's own pick does
    (Peter, 2026-12-21: "they should still be able to select Luna -
    that's their own choice"). A model sent without the flag (a
    preselected default an older app sends, the thread's chat model a
    reply route passes) is then not a pick: the account's default runs.
    False for every other account and every other case."""
    if picked or not model_id:
        return False
    provider = kept_provider(user)
    return bool(provider) and model_provider(model_id) != provider


def glean_choices(user):
    """The models *user* may run a glean on, in the order of
    SUPPORTED_MODELS (the order /nodes/models lists them in):

      - an admin: every active read model, as before;
      - everyone else: GPT-5.6 Luna and Haiku 5.5
        (GLEAN_MODEL_OPENAI_ONLY, GLEAN_MODEL_ANTHROPIC_ONLY), and each
        provider's default glean model (GLEAN_MODEL_ANTHROPIC /
        GLEAN_MODEL_OPENAI; GPT-5.6 Luna today) for a server that sets
        another, so their default is always one of their choices. Also
        an account that keeps to one provider (Peter, 2026-12-21: "they
        should still be able to select Luna - that's their own choice");
        only its default differs (resolve_read_model).

    Only active read models count."""
    supported = current_app.config.get("SUPPORTED_MODELS", {}) or {}
    if user is not None and getattr(user, "is_admin", False) is True:
        return [m for m in supported if _active_read_model(m)]
    config = current_app.config
    wanted = set()
    for provider, key in GLEAN_ONLY_MODEL_KEYS.items():
        if _active_read_model(config.get(key), provider):
            wanted.add(config.get(key))
    for key in GLEAN_MODEL_KEYS.values():
        if _active_read_model(config.get(key)):
            wanted.add(config.get(key))
    return [m for m in supported if m in wanted]


def _short_model_name(model_id):
    """The model's name without its version or provider: the words of its
    display name that hold no digit ("GPT-5.6 Luna" -> "Luna", "Haiku
    5.5" -> "Haiku"); the display name when nothing is left."""
    cfg = current_app.config.get("SUPPORTED_MODELS", {}).get(model_id) or {}
    full = cfg.get("display_name") or model_id or ""
    short = " ".join(w for w in full.split() if not any(
        ch.isdigit() for ch in w))
    return short or full


def glean_labels(user, choices=None):
    """{model id: the name the Glean picker shows *user*} for their
    choices (glean_choices): an admin the display names, as before;
    everyone else the names without version numbers ("Luna", "Haiku";
    Peter, 2026-12-21). Two choices that would read the same keep their
    display names."""
    choices = glean_choices(user) if choices is None else choices
    supported = current_app.config.get("SUPPORTED_MODELS", {}) or {}

    def full(m):
        return (supported.get(m) or {}).get("display_name") or m
    if user is not None and getattr(user, "is_admin", False) is True:
        return {m: full(m) for m in choices}
    short = {m: _short_model_name(m) for m in choices}
    counts = {}
    for name in short.values():
        counts[name] = counts.get(name, 0) + 1
    return {m: (name if counts[name] == 1 else full(m))
            for m, name in short.items()}


def glean_model_label(model_id, user):
    """The name of *model_id* as *user*'s Glean picker shows it, also for
    a model that is not among their choices (its short name for a person
    who is not an admin, unless one of their choices goes by it: GPT-6
    Luna stays "GPT-6 Luna" where "Luna" is GPT-5.6 Luna)."""
    labels = glean_labels(user)
    if model_id in labels:
        return labels[model_id]
    cfg = current_app.config.get("SUPPORTED_MODELS", {}).get(model_id) or {}
    full = cfg.get("display_name") or model_id
    if user is not None and getattr(user, "is_admin", False) is True:
        return full
    short = _short_model_name(model_id)
    return full if short in labels.values() else short


def glean_model_refusal(user, model_id):
    """The 400 text for a glean asked on *model_id*, which *user* may not
    choose (not in glean_choices), else None. The model is named as the
    person's picker would name it."""
    choices = glean_choices(user)
    if model_id in choices:
        return None
    labels = glean_labels(user, choices)
    asked = glean_model_label(model_id, user)
    names = [labels[m] for m in choices]
    if not names:
        return f"Glean is not available on {asked}."
    listed = (names[0] if len(names) == 1
              else ", ".join(names[:-1]) + " or " + names[-1])
    return f"Glean runs on {listed}; not on {asked}."
