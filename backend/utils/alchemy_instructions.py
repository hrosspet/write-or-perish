"""My instructions (Alchemical Mode, A.230): the document a walk leaves
behind, in the person's own words.

It is an ordinary artifact ("my-instructions", utils/alchemy.
INSTRUCTIONS_KIND): private, versioned, edited by the person on its page
like any other. One line is one instruction, written as

    - <their words> ([<section>](<link>), 22 December 2026)

The person may write anything else into it, in any form: every line that
is not empty and not a heading counts as an instruction, and their edit
wins. The guide names a line by a short key made of its words, so a line
the person changed meanwhile is not found and nothing is overwritten.
"""
import hashlib
import re
from datetime import datetime

from backend.extensions import db
from backend.models import UserArtifact

TITLE = "My instructions"
DESCRIPTION = ("What {name} understood from the book Loore walks through "
               "with them, in their own words.")
# generated_by of a version Loore wrote on the person's word, from a
# meeting. The person's own saves say "user", as every artifact.
WRITER = "alchemy"

_MONTHS = ("January February March April May June July August September "
           "October November December").split()
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
# As _place_text writes it, at the end of a line without spaces around it.
# The document is the person's to edit, so no part may read past the next
# place that could begin one: the time stays in proportion to the line.
_PLACE = re.compile(
    r"\((?:\[(?P<title>(?:\\.|[^\[\]\\])*)\]\((?P<link>[^()\s]*)\), "
    r"|(?P<plain>[^()]*), )?"
    r"(?P<date>\d{1,2} (?:" + "|".join(_MONTHS) + r") \d{4})\)$")


def day(at):
    return f"{at.day} {_MONTHS[at.month - 1]} {at.year}"


def one_line(text):
    return " ".join(str(text or "").split())


def key_of(words):
    """The short key by which the guide names a line."""
    return hashlib.sha256(
        one_line(words).lower().encode("utf-8")).hexdigest()[:6]


class Line:
    """One instruction: its key, the person's words, and where they came
    from as the line ends (``place``, "" when the person wrote it on
    their own)."""

    def __init__(self, index, raw):
        self.index = index
        body = _BULLET.sub("", raw).strip()
        match = _PLACE.search(body)
        self.words = (body[:match.start()] if match else body).strip()
        self.place = match.group(0).strip() if match else ""
        self.link = (match.group("link") or "") if match else ""
        self.key = key_of(self.words)


def lines_of(content):
    """The instructions in *content*, in order. Two lines of the same
    words get keys that differ."""
    out, seen = [], {}
    for index, raw in enumerate((content or "").split("\n")):
        text = raw.strip()
        if not text or text.startswith("#") or set(text) <= set("-*_ "):
            continue
        line = Line(index, raw)
        if not line.words:
            continue
        seen[line.key] = seen.get(line.key, 0) + 1
        if seen[line.key] > 1:
            line.key = f"{line.key}-{seen[line.key]}"
        out.append(line)
    return out


def _place_text(section_title, link, at):
    title = one_line(section_title)
    if title and link:
        title = title.replace("\\", "\\\\").replace("[", "\\[") \
            .replace("]", "\\]")
        link = link.replace("(", "%28").replace(")", "%29") \
            .replace(" ", "%20")
        return f"([{title}]({link}), {day(at)})"
    if title:
        return f"({title.replace('(', '[').replace(')', ']')}, {day(at)})"
    return f"({day(at)})"


def with_line(content, words, section_title, link, at, instead_of=None):
    """*content* with a new instruction, at the end, or in the place of the
    line *instead_of* (a Line). Without *words* that line is crossed out:
    it is gone from the text and stays in the version history."""
    rows = (content or "").rstrip().split("\n") if (content or "").strip() \
        else []
    new = None
    if words:
        new = f"- {one_line(words)} {_place_text(section_title, link, at)}"
    if instead_of is not None:
        rows[instead_of.index:instead_of.index + 1] = [new] if new else []
    elif new:
        rows.append(new)
    return "\n".join(rows).strip("\n")


def save(user, kind, title, content, writer=WRITER):
    """Store *content* as the newest version of the person's document (the
    caller commits). A document made here is "chat" at most: beside the
    person's words it holds names of a book's sections. A later version
    keeps what the person set."""
    previous = UserArtifact.latest_for(user.id, kind)
    artifact = UserArtifact(
        user_id=user.id, kind=kind,
        title=(previous.title if previous else title)[:128],
        description=(previous.description if previous
                     else DESCRIPTION.replace("{name}", user.username or
                                              "the person"))[:255],
        generated_by=writer, tokens_used=0,
        ai_usage=previous.ai_usage if previous else "chat",
        unlicensed_input=previous.unlicensed_input if previous else None)
    artifact.set_content(content)
    db.session.add(artifact)
    db.session.flush()
    return artifact


def latest_locked(user_id, kind):
    """The latest version, locked until the caller commits, so an edit on
    its page and a line from a meeting do not overwrite each other."""
    row = UserArtifact.latest_for(user_id, kind)
    for _ in range(3):
        if row is None:
            return None
        row = UserArtifact.query.filter_by(id=row.id) \
            .populate_existing().with_for_update().one()
        newest = UserArtifact.latest_for(user_id, kind)
        if newest is None or newest.id == row.id:
            return newest
        row = newest
    return row


def title_for(path):
    """The document's name: "My instructions", and for a walk through a
    second book the book's name with it."""
    from backend.utils.alchemy import INSTRUCTIONS_KIND
    if path.instructions_kind == INSTRUCTIONS_KIND:
        return TITLE
    return f"{TITLE}: {path.source.title}"


def set_words(user, path, step, words):
    """The person's *words* for a passage, written on the page: on the
    step, and as a line of the document in the place of the line the step
    had there; without words that line is crossed out. A line the person
    changed in the document meanwhile is theirs: it stays, and the new one
    is added. What they had found before the book said it is no line of
    the document until they put it there."""
    old = step.my_words
    if words == (old or ""):
        return
    how = {"writer": "user", **place_of(step.passage)}
    artifact = None
    if old:
        artifact, _ = change(user, path, words=words or None,
                             instead_of=key_of(old), **how)
    if words and artifact is None and not step.found_before:
        change(user, path, words=words, **how)
    step.set_my_words(words or None, path.data_key())
    step.my_words_at = datetime.utcnow() if words else None


def place_of(passage):
    """Where a line comes from: the passage's name and link."""
    if passage is None:
        return {"section_title": None, "link": None}
    from backend.utils.alchemy import passage_name
    return {"section_title": passage_name(passage), "link": passage.link}


def change(user, path, *, words=None, section_title=None, link=None,
           at=None, instead_of=None, writer=WRITER):
    """Add the person's *words*, replace the line whose key is
    *instead_of*, or cross it out. Returns (artifact, Line that went or
    None); (None, None) when that line is not there any more, and nothing
    was written. The caller commits."""
    from backend.utils.timefmt import user_local_time
    at = at or user_local_time(user)
    previous = latest_locked(user.id, path.instructions_kind)
    content = (previous.get_content() or "") if previous else ""
    old = None
    if instead_of is not None:
        old = next((x for x in lines_of(content) if x.key == instead_of),
                   None)
        if old is None:
            return None, None
    new = with_line(content, words, section_title, link, at, old)
    if new.strip() == content.strip():
        return previous, old
    return save(user, path.instructions_kind, title_for(path), new,
                writer), old
