"""What the agentic prompt says about the user's recent entries.

The prompt carried the last ~10,000 tokens of them word for word, on every
turn. Now they are read with the read_recent tool when the conversation
needs them (Peter, 2026-12-29): the memory artifact holds most of the same
facts. A thread that starts while there is no memory the AI may read (no
memory yet, an empty one, or its AI usage is None) still carries the window.

The default prompt therefore has two markers, filled in when a node's prompt
is read (Node.get_content), so the reply, the pre-warm, the thread page and
the exports all see one finished text:

- {recent_entries_place}: the end of the "Recent entries" line in the
  section on memory, where those entries are;
- {recent_entries_window}: the <recent_raw_data> block, or nothing.

Which of the two a thread has is decided once, when it starts, and kept as
a pin on its system prompt node (RAW_WINDOW_PIN, written by
context_artifacts.sync_context_artifacts), so a running thread's prompt
never changes. A prompt that names {user_recent_raw} itself (one a person
edited, and every thread started before this) has no marker and keeps its
window.

No import of the models here: they import this module.
"""
import re

RECENT_ENTRIES_PLACEHOLDER = "{recent_entries_place}"
RECENT_WINDOW_PLACEHOLDER = "{recent_entries_window}"
# How both begin (placeholders.PROMPT_TOKEN_NAMES).
RECENT_MARKER_NAME = "recent_entries_"

# NodeContextArtifact.artifact_type of "this thread's prompt carries the
# raw window". It points at no row: its artifact_id is always 0.
RAW_WINDOW_PIN = "recent_raw"

READ_WITH_TOOL = "They are not shown here; `read_recent` opens them."
SHOWN_BELOW = (
    "The last ~10,000 tokens from before this conversation are below, in "
    "`<recent_raw_data>`; `read_recent` also opens what was written in "
    "other conversations since.")

RAW_WINDOW_BLOCK = (
    "<recent_raw_data>\n"
    "The last ~10,000 tokens of raw entries (uncompressed). This window may "
    "overlap with the recent context summary above — when details differ, "
    "prefer the raw data as it is uncompressed and more precise.\n"
    "{user_recent_raw}\n"
    "</recent_raw_data>")

_WINDOW_WITH_BREAK = re.compile(re.escape(RECENT_WINDOW_PLACEHOLDER) + r"\n*")


def has_recent_markers(text):
    """Whether *text* leaves the recent entries to the thread's start."""
    return bool(text) and (
        RECENT_ENTRIES_PLACEHOLDER in text
        or RECENT_WINDOW_PLACEHOLDER in text)


def fill_recent_markers(text, with_window):
    """*text* with both markers filled in: with the raw window, or with
    the tool named in its place."""
    if not has_recent_markers(text):
        return text
    text = text.replace(RECENT_ENTRIES_PLACEHOLDER,
                        SHOWN_BELOW if with_window else READ_WITH_TOOL)
    if with_window:
        return text.replace(RECENT_WINDOW_PLACEHOLDER, RAW_WINDOW_BLOCK)
    return _WINDOW_WITH_BREAK.sub("", text)


def starts_without_memory(user_id):
    """Whether a thread that starts now has no memory the AI may read: the
    latest version is missing, empty, or kept from AI."""
    from backend.models import UserArtifact
    from backend.utils.privacy import AI_ALLOWED
    memory = UserArtifact.latest_for(user_id, "memory")
    return (memory is None or memory.ai_usage not in AI_ALLOWED
            or not (memory.get_content() or "").strip())
