"""Markdown shown as plain text: the preview of a shared entry. The cards of
the web (Bubble.js, withoutMarks) and of the iPhone (Bubble.swift) have the
same rule."""
import re

# A fenced block or a piece in backticks, closed or cut off by the end of
# the text. Code stays as it is written: a # or ** there is no mark.
_CODE = (r"(^[ \t]*(?:>[ \t]?)*(```|~~~)[^`\n]*(?:\n[\s\S]*?)?"
         r"(?:\n[ \t]*(?:>[ \t]?)*\2[^\n]*|(?![\s\S]))"
         r"|`+[^`\n]*(?:`+|(?![\s\S])))")
_LINE_MARKS = re.compile(
    _CODE + r"|^ {0,3}(?:#{1,6}[ \t]+|>[ \t]?)+", re.M)
_BOLD = re.compile(_CODE + r"|\*\*(\S(?:[^*]*\S)?)\*\*", re.M)
_BOLD_CUT_OFF = re.compile(_CODE + r"|(^|\s)\*\*(?=\S)", re.M)


def without_marks(text):
    """*text* without the marks of headings, quotes and bold, also of a
    bold that is cut off. A #hashtag keeps its #."""
    text = _LINE_MARKS.sub(r"\1", text or "")
    text = _BOLD.sub(r"\1\3", text)
    return _BOLD_CUT_OFF.sub(r"\1\3", text)
