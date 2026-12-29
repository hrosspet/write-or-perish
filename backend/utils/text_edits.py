"""Exact-text edits of a document: a list of {old_text, new_text}
replacements applied in order, all or nothing.

Shared by the artifact tool (update_artifact's `edits`, resolved in
tasks/llm_completion._resolve_artifact_write) and the todo merge
(utils/todo_merge_edits.py), so both refuse the same anchors the same way.
"""
from backend.utils import language_marks


def apply_text_edits(text, edits, not_found_hint="", marked=False):
    """Apply *edits* to *text* in order. Each edit's old_text must occur
    exactly once in the text as it is at that point (after the earlier
    edits) and is replaced by its new_text.

    All or nothing: the first edit that can't be applied stops the run,
    and nothing is returned but the error, which names the edit by its
    index so the model can fix that anchor. *not_found_hint* is added to
    the "not found" error (the artifact tool points at its full-text
    mode there; the todo merge has none).

    *marked* (the artifact tool): old_text is looked for in the text as
    people see it, without the marks of its languages (A.260), and the
    marks outside the change stay (language_marks.replaced).

    Returns (new_text, None) on success or (None, error_message).
    """
    for i, edit in enumerate(edits):
        if not isinstance(edit, dict):
            return None, f"edits[{i}] is not an object."
        old = edit.get("old_text") or ""
        new = edit.get("new_text")
        if not old:
            return None, (f"edits[{i}].old_text is empty — every edit "
                          "needs the exact text to replace.")
        if new is None:
            return None, f"edits[{i}].new_text is missing."
        shown = text
        if marked:
            shown = language_marks.visible(text)
            old = language_marks.as_shown(shown, old) or old
        count = shown.count(old)
        if count == 0:
            return None, (
                f"edits[{i}].old_text was not found in the current "
                f"version. Match the current text exactly (whitespace "
                f"included){not_found_hint}.")
        if count > 1:
            return None, (
                f"edits[{i}].old_text matches {count} places — include "
                f"more surrounding context so it's unique.")
        if shown == text:
            text = text.replace(old, new, 1)
        else:
            start = shown.find(old)
            text = language_marks.replaced(
                text, start, start + len(old), new)
    return text, None
