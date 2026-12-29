"""The read_recent tool: the user's most recent entries and the AI's
replies, word for word, when a conversation needs them (Peter, 2026-12-29).

They used to be in the agentic prompt on every turn, as {user_recent_raw};
that window is now there only in a thread that starts without a memory
(utils/recent_entries), and such a thread doesn't get the tool. The tool
renders through the same function, in the amount the model asks for: the
same rules on AI usage, deleted entries and other people's text
(llm_completion.get_user_recent_raw_content), without the lines that name
each session's prompt and artifacts.

Which entries: "recent" is recent now. The window ends where its thread
begins, so that a running thread's prompt never changes. The tool reads up
to the moment of the call, also what was written in other conversations
since this one began, and leaves out what the reply has in its context
already: the entries above it (_elsewhere). It chooses its entries here
(_Back, result_text), one after the other from the newest back, and passes
over what it can't show, so that nothing it can't show takes the place of
an older entry.

The call's record holds what was asked, the moment and the reply that
asked, never the text: as for every reading tool, the text is read again
from the entries when it is given to the model (llm_completion.
_retrieval_injection_text).
"""
from datetime import datetime

MIN_TOKENS = 1000
MAX_TOKENS = 10000
# The texts one entry quotes get at most this part of the amount together,
# so that a long quote leaves room for the entries before it. INTRODUCED
# CONSTANT.
QUOTE_PART = 4
# How far back a call looks for entries it can show: the first pass goes
# through this many tokens of entries, each next one through twice as many
# as the one before. One pass is enough unless most of the recent entries
# are in other people's threads; six are about 1.2 million tokens.
# INTRODUCED CONSTANTS.
FIRST_PASS_TOKENS = 2 * MAX_TOKENS
MAX_PASSES = 6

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
    "[read_recent: there is nothing to read. The user has no entries "
    "outside this conversation that you may read.]")


def _number(value):
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def amount(value):
    """The tokens to read for the *value* the model passed: within
    MIN_TOKENS and MAX_TOKENS, and MIN_TOKENS for what is no number."""
    return max(MIN_TOKENS, min(MAX_TOKENS, _number(value) or 0))


def call_record(inp, node):
    """What the record of a read_recent call holds besides its input.
    *node*: the reply that makes the call."""
    wanted = inp.get("tokens")
    record = {"status": "success", "tokens": amount(wanted),
              "before": datetime.utcnow().isoformat(), "reply": node.id}
    if wanted is not None and _number(wanted) != record["tokens"]:
        record["asked"] = str(wanted)[:20]
    return record


def _is_session_prompt():
    """SQL: export_data._is_system_prompt_node."""
    from backend.models import Node, NodeContextArtifact
    return Node.prompt_key.isnot(None) | Node.context_artifacts.any(
        NodeContextArtifact.artifact_type == "prompt")


def _elsewhere(reply_id):
    """The SQL conditions on the entries a call in the reply *reply_id*
    reads:

    - none that the reply has in its context: the entries above it, the
      reply itself, and the public copy of a share published from one of
      them (the shared text is in that entry). Everything beside them is
      read like any other conversation: another session under the same
      entry, another answer to it, the replies to such a public copy;
    - no reply still being written, and no recording still waiting for its
      transcript: they hold a placeholder until then;
    - no deleted entry and no session's prompt: neither is shown."""
    from sqlalchemy import or_
    from backend.extensions import db
    from backend.models import Node, ShareDraft
    from backend.utils.thread_tree import ancestor_chains
    from backend.utils.user_purge import IN_FLIGHT_STATUSES
    context = [reply_id] + [
        row.id for row in ancestor_chains([reply_id]).get(reply_id, ())]
    copies = [public_id for (public_id,) in db.session.query(
        ShareDraft.public_node_id).filter(
            ShareDraft.source_node_id.in_(context),
            ShareDraft.public_node_id.isnot(None))]
    return (
        Node.id.notin_(context + copies),
        *(or_(status.is_(None), status.notin_(IN_FLIGHT_STATUSES))
          for status in (Node.llm_task_status, Node.transcription_status)),
        Node.deleted_at.is_(None),
        ~_is_session_prompt(),
    )


class _Back:
    """The entries a call can show, from the newest before *moment* back:
    rows of id, parent_id, user_id, created_at and token_count, without
    their text. They are picked and placed by the window's own rules
    (export_data._preselect_node_ids, _window_places: an entry in somebody
    else's thread has no place in it), under the call's *conditions*.

    looked_back_to: set when the last pass (MAX_PASSES) ended before the
    account's first entry: where it ended."""

    def __init__(self, user_id, moment, conditions):
        self.user_id = user_id
        self.moment = moment
        self.conditions = conditions
        self.looked_back_to = None

    def __iter__(self):
        from backend.extensions import db
        from backend.models import Node
        from backend.routes.export_data import (
            _preselect_node_ids, _window_places)
        moment, tokens = self.moment, FIRST_PASS_TOKENS
        for _ in range(MAX_PASSES):
            ids = _preselect_node_ids(
                self.user_id, tokens, filter_ai_usage=True,
                created_before=moment, conditions=self.conditions)
            if not ids:
                return
            rows = db.session.query(
                Node.id, Node.parent_id, Node.user_id, Node.created_at,
                Node.token_count,
            ).filter(Node.id.in_(ids)).order_by(
                Node.created_at.desc(), Node.id.desc()).all()
            places = _window_places(rows, self.user_id, filter_ai_usage=True)
            yield from (row for row in rows if row.id in places)
            moment = rows[-1].created_at
            tokens *= 2
        self.looked_back_to = moment


def _prompts_above(rows):
    """The ids of the session prompts right above *rows*. They hold the
    place of the entries under them: with its prompt, a thread that is
    there from its first entry on is not shown as one continued."""
    from backend.extensions import db
    from backend.models import Node
    found = set()
    above = {row.parent_id for row in rows} - {row.id for row in rows}
    while above - {None}:
        prompts = db.session.query(Node.id, Node.parent_id).filter(
            Node.id.in_(above - {None}), Node.deleted_at.is_(None),
            _is_session_prompt()).all()
        found.update(row.id for row in prompts)
        above = {row.parent_id for row in prompts} - found
    return found


def _size(row):
    """The entry's length in tokens, as the window counts it."""
    from backend.models import Node
    from backend.utils.tokens import approximate_token_count
    if row.token_count is not None:
        return row.token_count
    return approximate_token_count(Node.query.get(row.id).get_content())


def _room(tokens):
    """What of an amount is there for entries."""
    from backend.routes.export_data import WINDOW_RESERVE_TOKENS
    return tokens - WINDOW_RESERVE_TOKENS


def _open_with(entry_id, read_full):
    return f" read_full opens it (ref {entry_id})." if read_full else ""


def _quote_note(read_full):
    """What follows a quoted text that was cut (export_data.
    ChosenWindow.quote_note)."""
    def note(node_id, tokens):
        return (f"\n[The quote is cut here: the quoted entry is about "
                f"{tokens} tokens long.{_open_with(node_id, read_full)}]")
    return note


def _what_is_earlier(entry, shown, tokens, back, read_full):
    """What to say about *entry*, the next one back from what is shown
    (None: there is none). *shown*: the tokens of the entries shown;
    *tokens*: the amount read. At the maximum a larger one can't be asked
    for, also where quotes took the room that *shown* leaves."""
    if entry is None:
        if back.looked_back_to is not None:
            return (f" The tool looked no further back than "
                    f"{back.looked_back_to:%Y-%m-%d}.")
        return " There is nothing earlier that you may read."
    size = _size(entry)
    text = (f" There is more before these; the next entry back is about "
            f"{size} tokens long.")
    if tokens < MAX_TOKENS and shown + size <= _room(MAX_TOKENS):
        return text + " To read on, call read_recent with a larger amount."
    return text + _open_with(entry.id, read_full)


def result_text(tr, user_id, licence=None, reference_titles=None,
                read_full=True):
    """What the model gets for the call recorded in *tr*. Everything the
    text holds reports to *licence*. *reference_titles*: how a saved
    reference the entries quote is shown (llm_completion.
    _recent_raw_reference_lines); the ids of those named for read_full are
    left in tr["references"]. *read_full*: whether that tool is there."""
    from backend.routes.export_data import ChosenWindow
    from backend.tasks.llm_completion import get_user_recent_raw_content
    from backend.utils.quotes import release_quotes
    before = datetime.fromisoformat(tr["before"])
    tokens = amount(tr.get("tokens"))
    asked = tr.get("asked")
    clamped = (f" You asked for {asked}; the tool reads {MIN_TOKENS} to "
               f"{MAX_TOKENS}." if asked else "")

    back = _Back(user_id, before, _elsewhere(tr["reply"]))
    entries = iter(back)
    newest = next(entries, None)
    if newest is None:
        if back.looked_back_to is None:
            return NOTHING_TO_READ
        return (f"[read_recent: there is nothing to read back to "
                f"{back.looked_back_to:%Y-%m-%d}, and the tool looks no "
                f"further.]")

    # An entry is shown whole or not at all. Where the newest one is longer
    # than the amount, the amount is doubled until it fits.
    used = _size(newest)
    while used > _room(tokens) and tokens < MAX_TOKENS:
        tokens = min(tokens * 2, MAX_TOKENS)
    if used > _room(tokens):
        return (f"[read_recent: the most recent entry alone is about {used} "
                f"tokens long, more than the tool reads at once."
                f"{_open_with(newest.id, read_full)}]")
    chosen, following = [newest], None
    for entry in entries:
        size = _size(entry)
        if used + size > _room(tokens):
            following = entry
            break
        chosen.append(entry)
        used += size

    read = get_user_recent_raw_content(
        user_id, created_before=before, max_tokens=tokens,
        licence=licence, reference_titles=reference_titles,
        window=ChosenWindow(
            ids=[row.id for row in chosen] + sorted(_prompts_above(chosen)),
            quote_tokens=tokens // QUOTE_PART,
            quote_note=_quote_note(read_full)))
    if read["reference_ids"]:
        tr["references"] = sorted(read["reference_ids"])
    # What the entries quote can take the place of the oldest ones chosen.
    shown = [row for row in chosen if row.id in read["node_ids"]]
    following = next(
        (row for row in chosen if row.id not in read["node_ids"]), following)
    earlier = _what_is_earlier(
        following, sum(map(_size, shown)), tokens, back, read_full)
    return (
        f"[The user's most recent entries and your replies, word for word, "
        f"from other conversations than this one, up to now "
        f"({before:%Y-%m-%d %H:%M} UTC): about {read['token_count']} tokens, "
        f"{shown[-1].created_at:%Y-%m-%d} to {shown[0].created_at:%Y-%m-%d}."
        f"{clamped} "
        f"The newest conversation comes first; inside a conversation the "
        f"entries are in the order they were written.{earlier}\n"
        f"{release_quotes(read['content'])}]")
