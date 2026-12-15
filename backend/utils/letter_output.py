"""The letter prompt's output, split into what the letter screen shows
(first letters, COHORT_V1; backend/prompts/first_letter.md).

The prompt asks for five numbered sections: 1 the tweets to reply under,
2 notes for the first message, 3 the letter in four labelled blocks and a
"Read through" line, 4 three candidate questions and a pick, 5 evidence
and confidence. The model writes them in slightly different shapes from
run to run: headings with "###" or "#", a question as "**Question:** …",
"*Question:* …" or a line in italics, a pick as "**My pick:**" or
"**Pick:**". ``parse_output`` reads all of those and never raises: what
it cannot find is left empty and named in ``problems``, and the caller
keeps the raw output whatever happens.

Pure text in, plain data out; nothing here is stored or logged.
"""
import re

# The letter's four blocks, by the label the prompt gives them.
LETTER_PARTS = ("opening", "public", "covered", "closing")
# The read-only sections, by their number in the prompt.
SECTION_KEYS = {1: "tweets", 2: "notes", 5: "evidence"}

_SECTION = re.compile(r"^\s{0,3}#{1,6}\s*(?:section\s*)?([1-5])[.):]\s*(.*)$",
                      re.I)
_LABEL = re.compile(r"^\s*(?:#{1,6}\s*)?\*{0,2}\[([^\]\n]{3,60})\]\*{0,2}"
                    r"(?!\()\s*:?\s*(.*)$")
_WORD_COUNT = re.compile(r"^\(?[^()]*\bwords?\)?\s*$", re.I)
_READ_THROUGH = re.compile(r"^\s*\*{0,2}read[ -]through\s*:?\s*\*{0,2}\s*:?\s*(.*)$",
                           re.I)
_RULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_CANDIDATE = re.compile(r"^\s*(?:#{1,6}\s*)?\*{0,2}\s*candidate\s*([1-9])\b"
                        r"[^*\n:]*\*{0,2}\s*:?\s*\*{0,2}\s*(.*)$", re.I)
_PICK = re.compile(r"^\s*(?:#{1,6}\s*)?\*{0,2}\s*(?:my\s+|final\s+|the\s+)?"
                   r"pick\s*:?\s*\*{0,2}\s*:?\s*(.*)$", re.I)
_QUESTION_LINE = re.compile(r"^\s*(?:[-*]\s+)?[*_]{0,2}\s*question\s*:?\s*"
                            r"[*_]{0,2}\s*:?\s*(.+)$", re.I)
_ITALIC_LINE = re.compile(r"^\s*(?:[*_])(?![*_\s])(.+?)(?<![*_\s])[*_]\s*$")


def _label_key(label):
    """Which of the letter's blocks a "[label]" names, or None."""
    words = " ".join(label.lower().replace("’", "'").split())
    if words.startswith("opening"):
        return "opening"
    if words.startswith("closing"):
        return "closing"
    if words.startswith("for you"):
        if "covered" in words or "private" in words:
            return "covered"
        if "public" in words:
            return "public"
    return None


def _sections(lines):
    """{number: (heading line index, body lines)} of the numbered
    sections."""
    found = []
    for i, line in enumerate(lines):
        m = _SECTION.match(line)
        if m:
            found.append((int(m.group(1)), i))
    out = {}
    for n, (number, start) in enumerate(found):
        end = found[n + 1][1] if n + 1 < len(found) else len(lines)
        if number not in out:
            out[number] = lines[start + 1:end]
    return out


def _clean_block(lines):
    """The lines as text: rules dropped at its ends, blank lines trimmed."""
    lines = list(lines)
    while lines and (not lines[0].strip() or _RULE.match(lines[0])):
        lines.pop(0)
    while lines and (not lines[-1].strip() or _RULE.match(lines[-1])):
        lines.pop()
    return "\n".join(lines).strip()


def _letter(lines):
    """({part: text}, read-through text) from the letter's section (or the
    whole output when it has no numbered section 3)."""
    parts, current, block = {}, None, []
    read_through = []
    reading = False

    def close():
        if current and current not in parts:
            parts[current] = _clean_block(block)

    for line in lines:
        if reading:
            if not line.strip() or _RULE.match(line):
                reading = False
                continue
            read_through.append(line.strip())
            continue
        m = _LABEL.match(line)
        key = _label_key(m.group(1)) if m else None
        if key:
            close()
            current = key
            rest = (m.group(2) or "").strip()
            block = [] if (not rest or _WORD_COUNT.match(rest)) else [rest]
            continue
        rt = _READ_THROUGH.match(line)
        if rt:
            close()
            current, block = None, []
            reading = True
            if rt.group(1).strip():
                read_through.append(rt.group(1).strip())
            continue
        if current and _RULE.match(line):
            close()
            current, block = None, []
            continue
        if current:
            block.append(line)
    close()
    return parts, " ".join(read_through).strip()


def _unquote(text):
    text = (text or "").strip()
    for _ in range(3):
        before = text
        text = text.strip().strip("*_").strip()
        if len(text) >= 2 and text[0] in "\"“'‘" \
                and text[-1] in "\"”'’":
            text = text[1:-1]
        if text == before:
            break
    return text.strip()


def _question_of(lines):
    """(question, index of its line) in a candidate's lines, or ("", -1)."""
    for i, line in enumerate(lines):
        m = _QUESTION_LINE.match(line)
        if m and _unquote(m.group(1)):
            return _unquote(m.group(1)), i
    for i, line in enumerate(lines):
        if not line.strip() or line.lstrip().startswith(("-", "|", ">")):
            continue
        m = _ITALIC_LINE.match(line)
        if m and "?" in m.group(1):
            return _unquote(m.group(1)), i
    for i, line in enumerate(lines):
        text = _unquote(line)
        if text.endswith("?") and not line.lstrip().startswith(("-", "|")):
            return text, i
    return "", -1


def _questions(lines):
    """([{text, notes}], model's pick index or None, the pick's lines)."""
    blocks, current, pick_lines = [], None, []
    in_pick = False
    for line in lines:
        m = _CANDIDATE.match(line)
        if m and not in_pick:
            current = [m.group(2)] if m.group(2).strip() else []
            blocks.append(current)
            continue
        p = _PICK.match(line)
        if p:
            in_pick = True
            current = None
            pick_lines.append(line.strip())
            continue
        if in_pick:
            if _RULE.match(line):
                in_pick = False
                continue
            pick_lines.append(line.rstrip())
            continue
        if current is not None:
            current.append(line)
    candidates = []
    for block in blocks[:3]:
        text, at = _question_of(block)
        notes = [ln for i, ln in enumerate(block) if i != at
                 and not _RULE.match(ln)]
        candidates.append({"text": text, "notes": _clean_block(notes)})
    pick = None
    pick_text = "\n".join(pick_lines).strip()
    first = pick_lines[0] if pick_lines else ""
    m = re.search(r"candidate\s*([1-9])", first, re.I)
    if m and int(m.group(1)) <= len(candidates):
        pick = int(m.group(1)) - 1
    elif first and "none" not in first.lower():
        # The pick names the question itself.
        named = _unquote(_PICK.match(first).group(1)).lower()
        for i, c in enumerate(candidates):
            if c["text"] and c["text"].lower() in named:
                pick = i
                break
    return candidates, pick, pick_text


def parse_output(text):
    """The model's output as the letter screen needs it:

    ``parts`` {opening, public, covered, closing}: the letter's blocks
    ("" for one not found); ``letter_found``: all four were found;
    ``questions`` up to three {text, notes}; ``pick``: the index of the
    model's pick (None for NONE or none found) and ``pick_note`` its line
    and reasons; ``sections`` {tweets, notes, evidence, read_through};
    ``problems``: what could not be found, as short phrases."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    sections = _sections(lines)
    letter_lines = sections.get(3, lines)
    parts, read_through = _letter(letter_lines)
    if not read_through and 3 in sections:
        _unused, read_through = _letter(lines)
    candidates, pick, pick_note = _questions(sections.get(4, []))
    out = {
        "parts": {k: parts.get(k, "") for k in LETTER_PARTS},
        "letter_found": all(parts.get(k) for k in LETTER_PARTS),
        "questions": candidates,
        "pick": pick,
        "pick_note": pick_note,
        "sections": {name: _clean_block(sections.get(n, []))
                     for n, name in SECTION_KEYS.items()},
        "problems": [],
    }
    out["sections"]["read_through"] = read_through
    for key in LETTER_PARTS:
        if not parts.get(key):
            out["problems"].append(f"no {key} block")
    if len(candidates) < 3:
        out["problems"].append(f"{len(candidates)} candidate questions")
    elif not all(c["text"] for c in candidates):
        out["problems"].append("a candidate without its question")
    if not pick_note:
        out["problems"].append("no pick")
    return out
