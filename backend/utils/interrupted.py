"""An answer of Loore's in a live conversation that the person spoke over
(Node.heard_chars): what was said, and the rest, which was never part of the
conversation, for people to read (docs/LIVE-CALL.md, "An answer that was
spoken over").

``interrupted_of`` gives both as Markdown with the line between them. Every
place that shows or hands on such an answer uses it: the thread, the Log,
quotes, public pages, the export. The model reads the whole text with one line
at the same place (utils/live_call_text.with_heard_line). Read aloud later it
is the whole text.
"""
import json

from backend.utils.markdown_cut import cut_markdown

SPOKE_HERE = "{who} spoke here. Loore didn't say the rest:"
SPOKE_BEFORE = "{who} spoke before Loore did. It would have said:"
# Nobody spoke: Stop was pressed, the page was left, or live gave way.
STOPPED_HERE = "Loore was stopped here. It didn't say the rest:"
STOPPED_BEFORE = "Loore was stopped before it spoke. It would have said:"
# A later part of the same answer (after it looked something up): the
# person spoke during an earlier part.
NEVER_SAID = "Loore didn't say this:"

# The mark of such an answer in Node.tool_calls_meta, among the other marks
# that no client shows (their names begin with "_").
STOPPED_MARKER = "_stopped"


def mark_stopped(node):
    from backend.utils.tool_meta import update_tool_meta
    update_tool_meta(node, STOPPED_MARKER, {}, append_if_missing=True)


def was_stopped(node):
    """Whether not the person's voice ended the answer *node*, but Stop, a
    page that was left, or live giving way."""
    from backend.utils.tool_record import shown_exactly
    stored = node.tool_calls_meta_stored
    if not stored:
        return False
    # The names stand beside the sealed record: nothing is decrypted.
    marks = shown_exactly(stored)
    if marks is None:
        try:
            marks = json.loads(node.tool_calls_meta)
        except (json.JSONDecodeError, TypeError):
            return False
    return any(isinstance(m, dict) and m.get("name") == STOPPED_MARKER
               for m in marks or [])


def interrupted_of(node, viewer_id=None, content=None):
    """{"said", "line", "rest"} of an interrupted answer, or None when it is
    none. *said* is "" when Loore had said nothing yet. The line says "You"
    to the person who spoke, and their name to everybody else (*viewer_id*
    None: a public page, the same for all)."""
    heard = node.heard_chars
    if heard is None or node.node_type != "llm" or node.deleted_at is not None:
        return None
    if content is None:
        content = node.get_content()
    said, rest = cut_markdown(content, heard)
    if not rest:
        return None
    if not said and _is_later_part(node):
        line = NEVER_SAID
    elif was_stopped(node):
        line = STOPPED_HERE if said else STOPPED_BEFORE
    else:
        line = SPOKE_HERE if said else SPOKE_BEFORE
    return {"said": said, "line": line.format(who=_who(node, viewer_id)),
            "rest": rest}


def _is_later_part(node):
    """Whether Loore had said an earlier part of this answer, to its end or
    not."""
    above = node.parent if node.parent_id is not None else None
    return (above is not None and above.node_type == "llm"
            and (above.heard_chars is not None
                 or above.continuation_node_id == node.id))


def _who(node, viewer_id):
    if viewer_id is not None and viewer_id == node.human_owner_id:
        return "You"
    # A deleted account is named nowhere (privacy.author_gone).
    from backend.models import User
    from backend.utils.privacy import author_gone
    person = (User.query.get(node.human_owner_id)
              if node.human_owner_id else None)
    if person is None or author_gone(node):
        return "Somebody"
    return f"@{person.username}"


def interrupted_fields(node, viewer_id=None, content=None):
    """For a serialized entry: ``interrupted`` (interrupted_of), or nothing.
    ``content`` beside it stays the whole text."""
    parts = interrupted_of(node, viewer_id, content)
    return {"interrupted": parts} if parts else {}


def said_only(node, content, viewer_id=None):
    """The text a preview is made of: of an interrupted answer only what
    was said."""
    parts = interrupted_of(node, viewer_id, content)
    if parts is None:
        return content
    # Nothing was said: the line's first sentence alone.
    return parts["said"] or parts["line"].split(". ")[0].rstrip(":.") + "."


def written_out(parts):
    """An interrupted answer as one text, for a file: the line stands in
    brackets between what was said and the rest."""
    return "\n\n".join(
        part for part in (parts["said"], f"[{parts['line']}]", parts["rest"])
        if part)


def for_a_reader(node, content, viewer_id=None):
    """*content* as it stands in a file for people (``written_out``)."""
    parts = interrupted_of(node, viewer_id, content)
    return content if parts is None else written_out(parts)


def moved_place(heard, old, new):
    """Node.heard_chars after an edit of the text from *old* to *new*: the
    same place in the words. None when the edit goes across that place, so
    that nobody can say any more where it is."""
    if old[:heard] == new[:heard]:
        return heard
    after = old[heard:]
    if after.strip() and new.endswith(after):
        return len(new) - len(after)
    return None
