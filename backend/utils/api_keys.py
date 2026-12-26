"""
API key utilities for Write or Perish.

This module provides functions to select the appropriate API keys based on
privacy/ai_usage settings. Separated from tasks to avoid circular imports.
"""
from backend.utils.privacy import (
    AIUsage, CIRCLE_INPUT, INPUT_MARKS, X_API_INPUT, X_API_PROVENANCES,
    effective_ai_usage, node_train_licence_clause, strongest_input,
    unlicensed_input,
)


def chain_inputs(node_chain) -> set:
    """The marks (INPUT_MARKS) the chain's own nodes carry: X API input
    (#689), text written from another person's writing in a shared thread
    (CIRCLE_INPUT), an errand's pages (WEB_INPUT). AI replies count here:
    one written from such input may repeat its words."""
    return {kind for kind in (unlicensed_input(n) for n in node_chain)
            if kind}


def determine_api_key_type(node_chain: list, logger=None) -> str:
    """
    Determine which API key type to use based on ai_usage settings of nodes.

    The most restrictive setting wins:
    - If ANY user node has ai_usage='chat', use 'chat' keys
    - If ALL user nodes have ai_usage='train', use 'train' keys

    Each node is read by its effective ai_usage (privacy.effective_ai_usage):
    an entry fetched through the X API counts as 'chat' whatever is stored
    (#689). An AI reply counts only when it was written from X API posts
    (``Node.unlicensed_input``): it may repeat their words.

    Args:
        node_chain: List of nodes in the conversation chain
        logger: Optional logger for warnings

    Returns:
        'chat' or 'train' indicating which key type to use
    """
    if chain_inputs(node_chain):
        return 'chat'

    # Only consider user nodes (not LLM responses) for determining key type
    user_nodes = [n for n in node_chain if n.node_type != "llm"]

    if not user_nodes:
        # No user content, default to chat (more restrictive)
        return 'chat'

    # Check if any node has ai_usage='chat' (but not 'train')
    # If so, we must use chat keys
    for node in user_nodes:
        ai_usage = effective_ai_usage(node)
        if ai_usage == AIUsage.CHAT:
            return 'chat'

    # If we get here, all nodes either have 'train' or 'none'.
    # 'none' does not reach LLM calls (the reply routes refuse it and the
    # completion task's context leaves it out), but default to 'chat' if it does
    for node in user_nodes:
        ai_usage = getattr(node, 'ai_usage', AIUsage.NONE)
        if ai_usage == AIUsage.NONE:
            if logger:
                logger.warning(f"Node {node.id} has ai_usage='none' but is in LLM context - using chat keys")
            return 'chat'

    # All nodes have ai_usage='train', safe to use train keys
    return 'train'


def get_api_keys_for_usage(config, key_type: str) -> dict:
    """
    Get the appropriate API keys based on the key type.

    Falls back to legacy single keys if separated keys are not configured.

    Args:
        config: Flask app config
        key_type: 'chat' or 'train'

    Returns:
        Dict with 'openai' and 'anthropic' keys
    """
    if key_type == 'train':
        openai_key = config.get("OPENAI_API_KEY_TRAIN") or config.get("OPENAI_API_KEY")
        anthropic_key = config.get("ANTHROPIC_API_KEY_TRAIN") or config.get("ANTHROPIC_API_KEY")
    else:  # 'chat' or any other case
        openai_key = config.get("OPENAI_API_KEY_CHAT") or config.get("OPENAI_API_KEY")
        anthropic_key = config.get("ANTHROPIC_API_KEY_CHAT") or config.get("ANTHROPIC_API_KEY")

    return {
        "openai": openai_key,
        "anthropic": anthropic_key
    }


# The settings that can hold each provider's API key, by role: chat and
# train (get_api_keys_for_usage), OpenAI's batch-only key
# (llm_batch.apply_batch_key_override) and the legacy single key the
# others fall back to.
API_KEY_SETTINGS = {
    "anthropic": (("chat", "ANTHROPIC_API_KEY_CHAT"),
                  ("train", "ANTHROPIC_API_KEY_TRAIN"),
                  ("legacy", "ANTHROPIC_API_KEY")),
    "openai": (("chat", "OPENAI_API_KEY_CHAT"),
               ("train", "OPENAI_API_KEY_TRAIN"),
               ("batch", "OPENAI_API_KEY_BATCH"),
               ("legacy", "OPENAI_API_KEY")),
}


def api_key_role(config, provider, api_key) -> str:
    """Which configured key *api_key* is, named by its role: "chat",
    "train", "batch" or "legacy"; roles joined with "/" when the same key
    is set in several settings (e.g. "chat/legacy"); "unknown" when it is
    none of them. For the admin alert of an account failure (#369): it
    says which key to fix without any part of the key itself."""
    settings = API_KEY_SETTINGS.get((provider or "").lower(), ())
    roles = [role for role, name in settings
             if api_key and config.get(name) == api_key]
    return "/".join(roles) or "unknown"


def api_key_role_settings(provider, role) -> list:
    """The setting names behind a role from api_key_role (several for a
    joined role), e.g. ["ANTHROPIC_API_KEY_CHAT"]; [] for "unknown"."""
    names = dict(API_KEY_SETTINGS.get((provider or "").lower(), ()))
    return [names[r] for r in (role or "").split("/") if r in names]


def get_openai_chat_key(config) -> str:
    """
    Get the OpenAI API key for chat/audio operations.

    Audio operations (transcription, TTS) always use the CHAT key since they
    don't involve training data - they're purely for user interaction.

    Falls back to legacy single key if CHAT key is not configured.

    Args:
        config: Flask app config

    Returns:
        OpenAI API key string
    """
    return config.get("OPENAI_API_KEY_CHAT") or config.get("OPENAI_API_KEY")


def get_speech_key(config) -> str:
    """The API key of the engine that makes speech (TTS_ENGINE):
    ElevenLabs' own (A.237), Azure's (A.238), or OpenAI's chat key for its
    two engines. Empty when it is not configured, and nothing can be read
    aloud."""
    engine = config.get("TTS_ENGINE") or "speech"
    if engine == "elevenlabs":
        return config.get("ELEVENLABS_API_KEY")
    if engine == "azure":
        return config.get("AZURE_SPEECH_KEY")
    return get_openai_chat_key(config)


class PayloadLicence:
    """The key decision for one turn, kept current as the payload grows.

    ``determine_api_key_type`` reads the nodes IN the chain. What those
    nodes resolve to is pulled in afterwards — a ``{quote:ID}`` of a node
    marked 'chat', a ``{quote_ext:ID}`` saved reference (someone else's
    writing, which Loore has no licence to train on), what a read_full or
    a semantic_search pulls in mid-turn — and none of it reached that
    decision (#325). Every resolution reports what it added here, and the
    caller reads ``key_type`` right before each provider call: a payload
    that has taken on unlicensed content goes out on the chat key,
    whichever call of the turn it is. The calls before the pull carried
    only licensed content and stay as sent.

    'train' means everything in the payload is licensed for training. One
    piece that is not drops the turn to 'chat', and it never goes back.
    """

    def __init__(self, key_type: str, logger=None, label: str = "payload",
                 track_rows: bool = False, requester_id=None):
        self._key_type = key_type
        # The user the turn is for (Circles): another person's writing in
        # a shared thread that a resolution pulls in marks what the turn
        # writes (CIRCLE_INPUT); the requester's own does not. None: no
        # such mark from resolutions (a collector of the user's own rows).
        self.requester_id = requester_id
        self._logger = logger
        self._label = label
        # Why it dropped, when it did: a licence used as a collector (one
        # placeholder's rows, one cached render) hands this on.
        self.reason = None
        # With *track_rows*, every row reported, licensed or not, by table
        # ({table: {ids}}): what a cached render's verdict rests on, to be
        # re-checked when the render is served again (#326).
        self.rows = {} if track_rows else None
        # The marks (INPUT_MARKS) of what the payload took in: X API posts
        # or text written from them (#689), another person's writing in a
        # shared thread or text written from it (CIRCLE_INPUT), an
        # errand's pages (WEB_INPUT). Recorded whether or not the key had
        # already dropped, since the reply and any artifact written in the
        # turn are marked from it.
        self.inputs = set()

    def track_row(self, table: str, row_ids) -> None:
        """Record rows the payload carries (a no-op unless tracking)."""
        if self.rows is not None and row_ids:
            self.rows.setdefault(table, set()).update(row_ids)

    @property
    def key_type(self) -> str:
        return self._key_type

    @property
    def unlicensed_input(self):
        """The mark for text written from this payload: X_API_INPUT
        (#689), CIRCLE_INPUT, WEB_INPUT, or None
        (privacy.strongest_input)."""
        return strongest_input(self.inputs)

    def mark(self, *kinds) -> None:
        """Record marked input (a cached render's, the chain's)."""
        self.inputs.update(k for k in kinds if k in INPUT_MARKS)

    def to_chat(self, reason: str, kind=None) -> None:
        """Drop to the chat key for the rest of the turn; *kind* is the
        mark of the input behind it (INPUT_MARKS), if any."""
        self.mark(kind)
        if self._key_type == AIUsage.CHAT.value:
            return
        self.reason = reason
        if self._logger:
            self._logger.info(
                "%s: %s; chat keys from here on (the chain said %r)",
                self._label, reason, self._key_type)
        self._key_type = AIUsage.CHAT.value

    def note_usage(self, ai_usage, what: str, row=None) -> None:
        """One row resolved into the payload, judged by its own setting:
        an artifact, the todo list, a search preview's node. *row* (the
        model instance) is recorded when tracking, and a row holding X API
        input (privacy.unlicensed_input: an entry fetched through the X
        API, a document derived from an X-prefilled account's writing, a
        reply written from such posts) counts as 'chat' whatever
        *ai_usage* says (#689)."""
        if row is not None:
            self.track_row(row.__tablename__, (row.id,))
            kind = unlicensed_input(row)
            if kind:
                self.to_chat(f"{what} holds {kind} input", kind)
                return
        if ai_usage != AIUsage.TRAIN.value:
            self.to_chat(f"{what} is {ai_usage!r}")

    def note_nodes(self, node_ids, what: str = "quoted node") -> None:
        """Nodes resolved into the payload by id — a ``{quote:ID}``, a
        read_full — whoever wrote them. Each node's own effective
        ai_usage decides, the same rule the chain's nodes are held to
        (an entry fetched through the X API, or a reply written from such
        posts, is never licensed, #689). Asked also once the key has
        dropped, for what the turn's reply is marked with."""
        self.track_row("node", node_ids)
        if not node_ids:
            return
        # Circles: what someone else wrote into a shared thread is never
        # licensed for training in another person's prompt, whatever its
        # own ai_usage. No early return: the rows below are still read for
        # the X API mark the turn's reply carries (#689).
        if self._key_type != AIUsage.CHAT.value:
            from backend.utils.privacy import others_shared_writing_ids
            others = others_shared_writing_ids(node_ids)
            if others:
                self.to_chat(f"{what} {min(others)} is another person's "
                             "writing in a shared thread")
        # ... and what the turn writes from another person's writing there
        # is marked (CIRCLE_INPUT): the requester's own is not.
        if self.requester_id is not None:
            from backend.utils.privacy import others_circle_writing_ids
            others = others_circle_writing_ids(node_ids, self.requester_id)
            if others:
                self.to_chat(f"{what} {min(others)} is another person's "
                             "writing in a shared thread", CIRCLE_INPUT)
        from sqlalchemy import not_
        from backend.models import Node
        rows = Node.query.with_entities(
            Node.id, Node.ai_usage, Node.provenance,
            Node.unlicensed_input).filter(
            Node.id.in_(set(node_ids)),
            not_(node_train_licence_clause(Node)),
        ).all()
        for node_id, ai_usage, provenance, mark in rows:
            if provenance in X_API_PROVENANCES or mark == X_API_INPUT:
                self.to_chat(f"{what} {node_id} holds X API input",
                             X_API_INPUT)
            elif mark == CIRCLE_INPUT:
                self.to_chat(f"{what} {node_id} was written from another "
                             "person's writing in a shared thread",
                             CIRCLE_INPUT)
            elif mark in INPUT_MARKS:
                self.to_chat(f"{what} {node_id} was written from {mark} "
                             "input", mark)
            else:
                self.to_chat(f"{what} {node_id} is {ai_usage!r}")

    def note_external(self, item_ids, what: str = "saved reference") -> None:
        """Saved references resolved into the payload — other people's
        writing, never licensed for training, whoever saved them."""
        ids = list(item_ids or ())
        if ids:
            self.to_chat(f"{what} {ids[0]} is other people's writing")


class ContextUsage:
    """The user's own rows each prompt placeholder resolved to (#326):
    the profile, recent context, the todo list, the artifacts, the recent
    raw archive — each row judged by its own ai_usage, as the chain's
    nodes are.

    Kept per placeholder rather than on the turn's licence directly. A
    placeholder resolves once per turn, for the first node carrying it,
    and the #192 cache replays the system prompt's render on later turns
    without resolving anything. So the turn's licence hears every
    placeholder that resolved (``reason()``), and a cached render stores
    the verdict of the placeholders in its own text (``reason(text)``)
    together with the rows that verdict covers (``rows(text)``), which a
    later hit re-checks (``rows_lost_licence``).
    """

    def __init__(self):
        self._licences = {}
        # The saved references the recent raw window names by the name
        # read_full opens them by (quotes.ReferenceLines.ids): with the
        # "External references" toggle off, the only ones it opens. A
        # cached render stores them with its text.
        self.named_references = set()

    def licence(self, placeholder: str) -> PayloadLicence:
        """The collector *placeholder*'s rows report to."""
        lic = self._licences.get(placeholder)
        if lic is None:
            lic = PayloadLicence(AIUsage.TRAIN.value, track_rows=True)
            self._licences[placeholder] = lic
        return lic

    def note_row(self, placeholder: str, row, what: str) -> None:
        """A row (a model instance with ``ai_usage``) *placeholder*
        rendered."""
        self.licence(placeholder).note_usage(row.ai_usage, what, row=row)

    def rows(self, text=None):
        """{table: sorted ids} of the rows behind every resolved
        placeholder, or those appearing in *text*."""
        merged = {}
        for placeholder, lic in self._licences.items():
            if text is not None and placeholder not in text:
                continue
            for table, ids in (lic.rows or {}).items():
                merged.setdefault(table, set()).update(ids)
        return {table: sorted(ids) for table, ids in merged.items()}

    def reason(self, text=None):
        """Why the rows keep the payload off the training key — of every
        placeholder that resolved, or of those appearing in *text* — or
        None when all of them are licensed."""
        for placeholder, lic in self._licences.items():
            if text is not None and placeholder not in text:
                continue
            if lic.reason:
                return lic.reason
        return None

    def inputs(self, text=None):
        """The marks (INPUT_MARKS) of what a placeholder that resolved (or
        one appearing in *text*) rendered: X API input (#689), text
        written from another person's writing in a shared thread."""
        kinds = set()
        for placeholder, lic in self._licences.items():
            if text is not None and placeholder not in text:
                continue
            kinds |= lic.inputs
        return kinds


def rows_lost_licence(rows):
    """Why rows a cached render was licensed on no longer are, or None.

    *rows* is ``ContextUsage.rows``. An entry, a reply in the user's
    threads, or the profile can be switched off 'train' after the render
    was cached, and nothing about the switch changes the cache key (#326
    review). Metadata only: one query per table, nothing decrypted. A
    table this does not know counts as lost, so the render is rebuilt.
    """
    from backend.models import (
        DeletedIntention, Node, UserArtifact, UserProfile,
        UserRecentContext, UserTodo,
    )
    models = {m.__tablename__: m for m in (
        DeletedIntention, Node, UserArtifact, UserProfile,
        UserRecentContext, UserTodo)}
    from sqlalchemy import distinct, not_
    from backend.utils.privacy import x_api_account
    for table, ids in (rows or {}).items():
        if not ids:
            continue
        model = models.get(table)
        if model is None:
            return f"unknown table {table!r} in the cached verdict"
        # An entry fetched through the X API, or text written from such
        # posts, is never licensed, whatever is stored (#689): a render
        # cached before the rule is rebuilt.
        if model is Node:
            unlicensed = not_(node_train_licence_clause(Node))
        elif hasattr(model, "unlicensed_input"):
            unlicensed = ((model.ai_usage != AIUsage.TRAIN.value)
                          | model.unlicensed_input.isnot(None))
        else:
            unlicensed = model.ai_usage != AIUsage.TRAIN.value
        hit = model.query.with_entities(model.id, model.ai_usage).filter(
            model.id.in_(list(ids)), unlicensed,
        ).first()
        if hit is not None:
            if hit[1] == AIUsage.TRAIN.value:
                return f"{table} {hit[0]} holds X API input"
            return f"{table} {hit[0]} is now {hit[1]!r}"
        if model is not Node:
            # A document derived from an X-prefilled account's writing.
            for (owner,) in model.query.with_entities(
                    distinct(model.user_id)).filter(model.id.in_(list(ids))):
                if x_api_account(owner):
                    return f"{table} rows of account {owner} hold X API input"
    return None
