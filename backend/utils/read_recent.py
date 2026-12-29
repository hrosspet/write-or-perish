"""The read_recent tool: the user's most recent entries and the AI's
replies, word for word, when a conversation needs them (Peter, 2026-12-29).

They used to be in the agentic prompt on every turn, as {user_recent_raw};
that window is now there only in a thread that starts without a memory
(utils/recent_entries). The tool reads the same window, in the amount the
model asks for: the same entries, the same rules on AI usage, deleted
entries and other people's text (llm_completion.
get_user_recent_raw_content), without the lines that name each session's
prompt and artifacts. It ends where the window ends, at the start of the
session (session_start), so nothing of the thread itself comes back.

The call's record holds what was asked and the session's start, never the
text: as for every reading tool, the text is read again from the entries
when it is given to the model (llm_completion._retrieval_injection_text).
"""
from datetime import datetime

MIN_TOKENS = 1000
MAX_TOKENS = 10000

READ_RECENT_TOOL = {
    "name": "read_recent",
    "description": (
        "Read the user's most recent entries and your replies, word for "
        "word, newest first. They are not in your context: from earlier "
        "conversations you only have your memory, your scratchpad and a "
        "short summary. Use this when the user talks about something as if "
        "you know it and you don't (\"as I said yesterday\", a name or an "
        "event you can't place), or when the exact wording of a recent "
        "exchange matters. Start with a small amount and read more if it "
        "isn't there. For anything older, or when you know the topic but "
        "not the time, use semantic_search. Tell the user that you're "
        "looking at your recent conversations. Always produce a text "
        "response alongside the call."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "tokens": {
                "type": "integer",
                "description": (
                    "How much to read, 1000 to 10000. About 1000 is the "
                    "end of the last conversation, 10000 is several."
                ),
            },
        },
        "required": ["tokens"],
    },
}

NOTHING_TO_READ = (
    "[read_recent: there is nothing to read. The user has no entries from "
    "before this conversation that you may read.]")


def _number(value):
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def amount(value):
    """The tokens to read for the *value* the model passed: within
    MIN_TOKENS and MAX_TOKENS, and MIN_TOKENS for what is no number."""
    return max(MIN_TOKENS, min(MAX_TOKENS, _number(value) or 0))


def session_start(node_chain, user_id):
    """When this session began: its prompt node was made, the moment the
    raw window ends at too. In somebody else's thread, where the prompt is
    not the user's: their own first entry in it."""
    from backend.utils.session_helpers import AGENTIC_PROMPT_KEYS
    own = [n for n in node_chain
           if (n.human_owner_id or n.user_id) == user_id]
    node = next((n for n in own
                 if n.get_prompt_key() in AGENTIC_PROMPT_KEYS), None)
    return (node or (own or node_chain)[0]).created_at


def call_record(inp, node_chain, user_id):
    """What the record of a read_recent call holds besides its input."""
    wanted = inp.get("tokens")
    record = {"status": "success", "tokens": amount(wanted),
              "before": session_start(node_chain, user_id).isoformat()}
    if wanted is not None and _number(wanted) != record["tokens"]:
        record["asked"] = str(wanted)[:20]
    return record


def _entry_before(user_id, moment):
    """The user's newest readable entry (or a reply to them) from before
    *moment*, or None: picked as the window picks its entries, without
    the prompts of sessions."""
    from backend.models import Node
    from backend.routes.export_data import _preselect_node_ids
    while True:
        ids = _preselect_node_ids(
            user_id, 1, filter_ai_usage=True, created_before=moment)
        if not ids:
            return None
        rows = Node.query.filter(Node.id.in_(ids)).all()
        entries = [n for n in rows
                   if n.deleted_at is None and not n.is_system_prompt]
        if entries:
            return max(entries, key=lambda n: (n.created_at, n.id))
        moment = min(n.created_at for n in rows)


def _size(node):
    from backend.utils.tokens import approximate_token_count
    return node.token_count or approximate_token_count(node.get_content())


def _what_is_earlier(entry, tokens, read_full):
    """What to say about *entry*, the next one back from what is shown."""
    if entry is None:
        return " There is nothing earlier that you may read."
    size = _size(entry)
    text = (f" There is more before these; the next entry back is about "
            f"{size} tokens long.")
    if tokens < MAX_TOKENS and size < MAX_TOKENS:
        return text + " To read on, call read_recent with a larger amount."
    return text + _open_with(entry, read_full)


def _open_with(entry, read_full):
    return f" read_full opens it (ref {entry.id})." if read_full else ""


def result_text(tr, user_id, licence=None, reference_titles=None,
                read_full=True):
    """What the model gets for the call recorded in *tr*. Everything the
    text holds reports to *licence*. *reference_titles*: how a saved
    reference the entries quote is shown (llm_completion.
    _recent_raw_reference_lines); the ids of those named for read_full are
    left in tr["references"]. *read_full*: whether that tool is there."""
    from backend.tasks.llm_completion import get_user_recent_raw_content
    from backend.utils.quotes import release_quotes
    before = datetime.fromisoformat(tr["before"])
    tokens = amount(tr.get("tokens"))
    asked = tr.get("asked")
    clamped = (f" You asked for {asked}; the tool reads {MIN_TOKENS} to "
               f"{MAX_TOKENS}." if asked else "")

    # An entry is shown whole or not at all. Where the newest one is longer
    # than the amount, the amount is doubled until it fits.
    read = None
    while read is None:
        read = get_user_recent_raw_content(
            user_id, created_before=before, max_tokens=tokens,
            licence=licence, reference_titles=reference_titles,
            for_tool=True)
        if read is None:
            if tokens >= MAX_TOKENS:
                break
            tokens = min(tokens * 2, MAX_TOKENS)
    if read is None:
        entry = _entry_before(user_id, before)
        if entry is None:
            return NOTHING_TO_READ
        return (f"[read_recent: the most recent entry alone is about "
                f"{_size(entry)} tokens long, and the tool reads at most "
                f"{MAX_TOKENS}.{_open_with(entry, read_full)}]")

    if read["reference_ids"]:
        tr["references"] = sorted(read["reference_ids"])
    earlier = _what_is_earlier(
        _entry_before(user_id, read["earliest"]), tokens, read_full)
    return (
        f"[The user's most recent entries and your replies, word for word, "
        f"from before this conversation (it began {before:%Y-%m-%d %H:%M} "
        f"UTC): about {read['token_count']} tokens, "
        f"{read['earliest']:%Y-%m-%d} to {read['latest']:%Y-%m-%d}.{clamped} "
        f"The newest conversation comes first; inside a conversation the "
        f"entries are in the order they were written.{earlier}\n"
        f"{release_quotes(read['content'])}]")
