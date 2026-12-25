"""The inferred intentions a person deleted (models.DeletedIntention), and
how whatever infers intentions is told about them (docs/INTRODUCTIONS.md,
"Inferred intentions").

Three places infer intentions for an account, and each asks this module:

* The run that reads the whole writing (utils/intentions_windows). Its
  merge, the one step that writes the list, gets the names and first
  sentences of the deleted ones (``message``, with the paragraph
  prompts/intentions_deleted.txt). The steps before it, which only list
  what each stretch of the writing holds, are not told: the merge decides,
  and it always runs at the account's own provider.
* backend/scripts/backfill_intentions.py, in its one request (``note``).
* A conversation. The assistant reads the ones deleted before the
  conversation started, under the list itself (``conversation_note``).

What a model is told it may still not follow. So nothing of the name is
saved again as inferred: a run's list is saved without it (``dropped``),
and the assistant's update_artifact is refused with the reason
(``again_error``). The person can put anything back themselves, and so can
the assistant when they say it is theirs.

A deleted intention whose name is on a list the person saves (they wrote
it, or restored an earlier version) is no longer one: its row goes
(``theirs_again``), so that the name counts as theirs also after a run
gives the intention another one. Everything here is empty, and no prompt
changes, for an account without Introductions.
"""
from backend.extensions import db
from backend.models import DeletedIntention, User, UserArtifact
from backend.utils import intention_entries as entries

KIND = "intentions"
PROMPT_FILE = "intentions_deleted.txt"
HEADING = "Deleted by the person"

# INTRODUCED NUMBER (heuristic, 2026-12-22): the newest this many are
# named to a model. Longer than any list of intentions, and about 5,000
# tokens at the most.
MOST_NAMED = 100

_CONVERSATION = (
    "[The user read these inferred intentions and deleted them. Don't "
    "record them under Inferred again, under these names or other ones, and "
    "don't raise them. If the user says themselves that one is theirs, it "
    "goes under Endorsed.]")


def rows_of(user_id):
    return (DeletedIntention.query.filter_by(user_id=user_id)
            .order_by(DeletedIntention.id.desc()))


def iter_export_part(user):
    """The data download's part: what the person deleted, whatever the
    switch says; nothing when there is nothing."""
    rows = rows_of(user.id).all()
    if not rows:
        return
    yield ("# Intentions you deleted\n\nInferred intentions you deleted on "
           "your Intentions page. Loore keeps them so that it doesn't infer "
           "them again.\n\n")
    for row in reversed(rows):
        head, _, rest = row.get_entry()["block"].strip().partition("\n")
        yield "\n\n".join(x for x in (
            head, f"**Deleted:** {row.created_at:%Y-%m-%d %H:%M:%S UTC}",
            rest.strip()) if x) + "\n\n---\n\n"


def _open(user_id):
    from backend.utils.introduction_jobs import introductions_available
    return introductions_available(User.query.get(user_id))


def endorsed(entry):
    return entry.kind == entries.ENDORSED


def theirs_again(version, which=lambda entry: True):
    """*version* of a list is saved by the person, or at their word: the
    deleted intentions that stand on it are not deleted any more. *which*
    of its entries count: all of them, or those it says. The caller
    commits, with the version."""
    if version.kind != KIND or not _open(version.user_id):
        return
    rows = rows_of(version.user_id).all()
    if not rows:
        return
    there = {entries.normal_name(e.name)
             for e in entries.parse(version.get_content()) if which(e)}
    for row in rows:
        if entries.normal_name(row.get_entry()["name"]) in there:
            db.session.delete(row)


def _in_force(user_id, listed=None, before=None, for_ai=True):
    """[(row, entry)] of the deleted intentions whose names are not on
    *listed* (the text of the list; the current one's when None), the
    newest first, each name once.
    ``before``: only those deleted until then. ``for_ai``: only those a
    model may read, and at most MOST_NAMED."""
    from backend.utils.encryption import prefetch_deks
    from backend.utils.privacy import AI_ALLOWED
    if not _open(user_id):
        return []
    query = rows_of(user_id)
    if before is not None:
        query = query.filter(DeletedIntention.created_at < before)
    if for_ai:
        query = query.filter(DeletedIntention.ai_usage.in_(list(AI_ALLOWED)))
    rows = query.all()
    if not rows:
        return []
    if listed is None:
        latest = UserArtifact.latest_for(user_id, KIND)
        listed = latest.get_content() if latest is not None else ""
    prefetch_deks([r.entry for r in rows])
    seen, found = entries.names(listed), []
    for row in rows:
        entry = row.get_entry()
        name = entries.normal_name(entry["name"])
        if name not in seen:
            seen.add(name)
            found.append((row, entry))
    return found[:MOST_NAMED] if for_ai else found


def _lines(found):
    return "\n".join(
        f"- {e['name']}" + (f": {e['first']}" if e["first"] else "")
        for _, e in found)


# ── A run ───────────────────────────────────────────────────────────────

def paragraph():
    """What the deleted ones mean to a run, for its prompt."""
    from backend.utils.intentions_windows import prompt_text
    return prompt_text(PROMPT_FILE).strip()


def message(user):
    """The deleted intentions as a run reads them, or None."""
    found = _in_force(user.id)
    return f"{HEADING}\n\n{_lines(found)}" if found else None


def note(user):
    """Paragraph and list in one text, or None."""
    text = message(user)
    return f"{paragraph()}\n\n{text}" if text else None


def dropped(user, text):
    """The list a run wrote, without what the person deleted."""
    found = _in_force(user.id, for_ai=False)
    if not found:
        return text
    return entries.without_names(
        text, {entries.normal_name(e["name"]) for _, e in found})


# ── A conversation ──────────────────────────────────────────────────────

def conversation_note(user_id, listed, before=None):
    """(the text under the list in a conversation's prompt, the rows it
    names), or (None, []). *listed* and *before* are the conversation's
    own, the version of the list it reads and when it started, so that the
    text is the same in each of its replies."""
    found = _in_force(user_id, listed, before=before)
    if not found:
        return None, []
    return f"{_CONVERSATION}\n{_lines(found)}", [row for row, _ in found]


def again_error(user_id, version, new):
    """Why the assistant's new text for the list is not saved over
    *version*: it infers an intention the person deleted. None when it
    does not. The sentence is kept with the reply, unencrypted: it names
    the entries by their place, not by their words."""
    if not _open(user_id):
        return None
    previous = (version.get_content() or "") if version is not None else ""
    before = {entries.normal_name(e.name) for e in entries.parse(previous)
              if e.kind == entries.INFERRED}
    inferred = [entries.normal_name(e.name) for e in entries.parse(new)
                if e.kind == entries.INFERRED]
    if not set(inferred) - before:
        return None
    gone = {entries.normal_name(e["name"])
            for _, e in _in_force(user_id, previous, for_ai=False)} - before
    again = [str(n) for n, name in enumerate(inferred, 1) if name in gone]
    if not again:
        return None
    return ("The user read an inferred intention like this one and deleted "
            "it, so it can't be added under Inferred again (counted from "
            f"the top, inferred entry {', '.join(again)} of your new text). "
            "Leave it out. If the user says themselves that it is theirs, "
            "add it under Endorsed.")
