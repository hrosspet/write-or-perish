"""What Loore changed by itself, line by line (A.242, LOORE_CHANGES_V1).

A reply that wrote to an artifact (memory, intentions, a custom page) keeps
the ids of the version it wrote and the one before it (tool_calls_meta,
#604). From these two texts the thread page shows its owner the change
itself, under the reply that announces it, as it stands in the page now,
and lets them take it out, put the old lines back, or write their own words
in its place.

The person's edit wins: each of these saves a version of their own on top
of the page as it is now, and touches only the lines of that one change. If
these lines are not in the page any more as Loore wrote them and where Loore
wrote them, or if that is in doubt (the person has the same line elsewhere),
nothing is changed and the page says so. What the person did is kept with
the reply's record (``PERSON_KEY``), so that later turns of the thread are
told (person_note) and a reload shows it.

Writes the person approved in the approval dialog are left out: they saw
them before they were saved.
"""
import difflib
import json
import re

from backend.extensions import db
from backend.models import Node, UserArtifact
from backend.utils.artifact_versions import stored_version

# In an update_artifact entry of tool_calls_meta: what the person did with
# the changes of that write, {"<number of the change>": {"action":
# "taken_out" | "changed", "artifact_id": the version it made, "from": the
# version the changes were counted from (None: a new page)}}.
PERSON_KEY = "person"
TAKEN_OUT = "taken_out"
CHANGED = "changed"

# The model's own notes for the next session: shown after the pages a
# person knows, when one reply changed several.
_LAST_KINDS = ("scratchpad",)
# The digest of the saved references is rebuilt by a job, so taking a line
# out of it would not last (tasks/external_digest.py DIGEST_KIND).
_LEFT_OUT_KINDS = ("external_digest",)

_HEADING = re.compile(r"(#{1,6})\s")
# A line of bold words alone, which pages use as a heading.
_BOLD_HEADING = re.compile(r"\*\*[^*]+\*\*:?\s*$")
_NO_HEADING = 99

_USAGE_ORDER = ("none", "chat", "train")


def enabled():
    from flask import current_app
    return bool(current_app.config.get("LOORE_CHANGES_V1", False))


def _owner_id(node):
    return node.human_owner_id or node.user_id


def _finished(node):
    return node.node_type == "llm" and node.deleted_at is None \
        and node.llm_task_status not in ("pending", "processing")


def nodes_with_changes(nodes, user_id):
    """The ids among *nodes* of *user_id*'s own finished replies whose
    record has a saved write. Reads names and outcomes only: nothing is
    decrypted (tool_record.shown_entries)."""
    if not enabled() or user_id is None:
        return []
    from backend.utils.tool_record import shown_entries
    return [
        n.id for n in nodes
        if _finished(n) and _owner_id(n) == user_id
        and any(e.get("name") == "update_artifact"
                and e.get("status") == "success"
                for e in shown_entries(n.tool_calls_meta_stored)
                if isinstance(e, dict))]


# ── The runs of changed lines ────────────────────────────────────────────

def _lines(text):
    return (text or "").split("\n")


def _said(lines):
    return [line for line in lines if line.strip()]


def _edges(lines):
    """(first, end) of *lines* without the blank ones around them."""
    said = [k for k, line in enumerate(lines) if line.strip()]
    return (said[0], said[-1] + 1) if said else (len(lines), len(lines))


def _trimmed(lines):
    first, end = _edges(lines)
    return lines[first:end]


def _headings_only(lines):
    said = _said(lines)
    return bool(said) and all(line.startswith("#") for line in said)


def changes_between(old_text, new_text):
    """The runs of lines that differ from *old_text* to *new_text*, in
    order: {"type": "added" | "replaced" | "removed", "old", "new": the
    lines, blank ones included, "at": (first, end) of the new lines}. A
    run of blank lines alone is none. A new page is one change, without
    its title; a new heading is one change with the lines under it."""
    old, new = _lines(old_text), _lines(new_text)
    if not _said(old) and _said(new):
        first = next(k for k, line in enumerate(new) if line.strip())
        if new[first].startswith("# ") and _said(new[first + 1:]):
            first = next(k for k in range(first + 1, len(new))
                         if new[k].strip())
        end = max(k for k, line in enumerate(new) if line.strip()) + 1
        return [{"type": "added", "old": [], "new": new[first:end],
                 "at": (first, end)}]
    spans = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
            a=old, b=new).get_opcodes():
        if tag == "equal":
            continue
        if spans:
            a1, a2, b1, b2 = spans[-1]
            if (not _said(old[a1:a2]) and _headings_only(new[b1:b2])
                    and not _said(new[b2:j1])):
                spans[-1] = (a1, i2, b1, j2)
                continue
        spans.append((i1, i2, j1, j2))
    runs = []
    for i1, i2, j1, j2 in spans:
        before, after = old[i1:i2], new[j1:j2]
        if not _said(before) and not _said(after):
            continue
        runs.append({
            "type": ("added" if not _said(before)
                     else "removed" if not _said(after) else "replaced"),
            "old": before, "new": after, "at": (j1, j2)})
    return runs


def _level(line):
    """How high a heading *line* is: 1 to 6, 7 for a bold one, or
    _NO_HEADING."""
    match = _HEADING.match(line)
    if match:
        return len(match.group(1))
    return 7 if _BOLD_HEADING.match(line) else _NO_HEADING


def _parts(lines, top):
    """The parts of a page: (name, first, end), each from one heading
    higher than *top* to the next. The name is the heading's, with those
    above it."""
    parts, above = [((), 0)], ()
    for k, line in enumerate(lines):
        level = _level(line)
        if level < top:
            above = tuple(h for h in above if h[0] < level) + (
                (level, line.strip()),)
            parts.append((above, k))
    ends = [first for _, first in parts[1:]] + [len(lines)]
    return [(name, first, end) for (name, first), end in zip(parts, ends)]


def _same_part(written, now, at, top):
    """The part of *written* the line *at* is in and the same part of
    *now*, each as (first, end); None when *now* doesn't have it, or not
    as many of that name."""
    parts = _parts(written, top)
    part = [p for p in parts if p[1] < at][-1] if at else parts[0]
    namesakes = [p for p in parts if p[0] == part[0]]
    same = [p for p in _parts(now, top) if p[0] == part[0]]
    if len(same) != len(namesakes):
        return None
    return part[1:], same[namesakes.index(part)][1:]


def _beside(lines, first, end):
    """The lines with words next to *first*:*end*, above and below."""
    return (next(iter(_said(reversed(lines[:first]))), None),
            next(iter(_said(lines[end:])), None))


def _place_in(change, written, now):
    """Where *change* (of changes_between, its lines in the text *written*)
    stands in the text *now*: (first, end), or None when its lines are not
    there as they were written, or when these might be other lines with
    the same words.

    Two lines with the same words can't be told apart, so the place must
    be the one Loore wrote to: under the same heading, next to a line it
    stood next to, and with every other copy under that heading still
    there. Lines that were taken out must not be back in the page."""
    j1, j2 = change["at"]
    written, now = _lines(written), _lines(now)
    if written == now:
        return j1, j2
    top = min(map(_level, change["old"] + change["new"]),
              default=_NO_HEADING)
    parts = _same_part(written, now, j1, top)
    if parts is None or any(now.count(line) > written.count(line)
                            for line in _said(change["old"])):
        return None
    (start, end), (now_start, now_end) = parts
    before, after = written[start:end], now[now_start:now_end]
    if any(after.count(line) < before.count(line)
           for line in _said(change["new"])):
        return None
    j1, j2 = j1 - start, j2 - start
    place = _aligned(before, after, j1, j2)
    if place is None:
        return None
    was, now_is = _beside(before, j1, j2), _beside(after, *place)
    if was != (None, None) and not any(
            a is not None and a == b for a, b in zip(was, now_is)):
        return None
    # A heading comes or goes with the lines under it: no line the person
    # has added since may change the heading it stands under.
    if (top < _NO_HEADING and now_is[1] not in (was[1], None)
            and _level(now_is[1]) > top):
        return None
    return place[0] + now_start, place[1] + now_start


def _aligned(before, after, j1, j2):
    """Where the lines *j1*:*j2* of *before* are in *after*, or None."""
    where = {}
    for a, b, size in difflib.SequenceMatcher(
            a=before, b=after).get_matching_blocks():
        where.update({a + k: b + k for k in range(size)})
    if j1 == j2:
        # Lines Loore removed: after the line above, else before the one
        # below.
        if j1 - 1 in where:
            return (where[j1 - 1] + 1,) * 2
        return (where[j1],) * 2 if j1 in where else None
    places = [where.get(j) for j in range(j1, j2)]
    if None not in places and places[-1] - places[0] == j2 - j1 - 1:
        return places[0], places[-1] + 1
    # Matched elsewhere by the diff: once and nowhere else.
    found = [k for k in range(len(after) - (j2 - j1) + 1)
             if after[k:k + j2 - j1] == before[j1:j2]]
    return (found[0], found[0] + j2 - j1) if len(found) == 1 else None


# ── A reply's writes ─────────────────────────────────────────────────────

def _entries(node):
    try:
        meta = json.loads(node.tool_calls_meta or "[]")
    except (json.JSONDecodeError, TypeError):
        return []
    return meta if isinstance(meta, list) else []


def _writes(node, user_id):
    """The reply's saved writes, one per page: {"entry", "version": the
    version it left, "previous": the one before it (None: a new page)}.
    Several writes to one page in a row are one, from the first one's
    previous version to the last one's."""
    writes = []
    for entry in _entries(node):
        if not (isinstance(entry, dict)
                and entry.get("name") == "update_artifact"
                and entry.get("status") == "success"
                and "approval" not in entry
                and "previous_artifact_id" in entry):
            continue
        version = stored_version(entry.get("artifact_id"), user_id)
        if version is None or version.kind in _LEFT_OUT_KINDS:
            continue
        previous = None
        if entry["previous_artifact_id"] is not None:
            previous = stored_version(entry["previous_artifact_id"], user_id)
            if previous is None:
                continue
        for write in writes:
            if (previous is not None and write["version"].id == previous.id):
                write.update(entry=entry, version=version)
                break
        else:
            writes.append(
                {"entry": entry, "version": version, "previous": previous})
    return writes


def _texts(write):
    previous = write["previous"]
    return ((previous.get_content() or "") if previous is not None else "",
            write["version"].get_content() or "")


def _done(entry, number):
    done = (entry.get(PERSON_KEY) or {}).get(str(number))
    return done if isinstance(done, dict) else None


def _can_undo(done, latest):
    """While the version the person made is still the page, as they left
    it (a tick edits it in place and stamps it)."""
    return (latest is not None and latest.id == done.get("artifact_id")
            and latest.updated_at is None)


def _own_words(done, user_id, now):
    """The lines the person wrote in place of a change, while the page
    still has them as saved; else None."""
    from backend.utils.artifact_versions import previous_version
    version = stored_version(done.get("artifact_id"), user_id)
    before = previous_version(version) if version is not None else None
    if before is None:
        return None
    written = version.get_content() or ""
    runs = changes_between(before.get_content(), written)
    if len(runs) != 1 or _place_in(runs[0], written, now) is None:
        return None
    return _trimmed(runs[0]["new"]) or None


def changes_of(node, user_id):
    """The changes of *node*'s writes for its owner's page, each with its
    ``state``: "stands" (the lines are in the page as Loore wrote them),
    "taken_out", "changed" (the person wrote their own words, given as
    ``lines`` while they stand), or "gone" (the page has changed there
    since). A page deleted since has none."""
    writes = _writes(node, user_id)
    from backend.utils.encryption import prefetch_deks
    latest_of = {w["version"].kind: UserArtifact.latest_for(
        user_id, w["version"].kind) for w in writes}
    prefetch_deks([r.content for w in writes for r in (
        w["version"], w["previous"]) if r is not None]
        + [r.content for r in latest_of.values() if r is not None])
    items = []
    for write in sorted(writes,
                        key=lambda w: w["version"].kind in _LAST_KINDS):
        version = write["version"]
        latest = latest_of[version.kind]
        if latest is None:
            continue
        old_text, written = _texts(write)
        now = latest.get_content() or ""
        for number, change in enumerate(changes_between(old_text, written)):
            done = _done(write["entry"], number)
            item = {
                "version_id": version.id, "number": number,
                "kind": version.kind, "title": latest.title,
                "private": latest.privacy_level == "private",
                "type": change["type"],
                "old_lines": _trimmed(change["old"]),
                "lines": _trimmed(change["new"]),
            }
            if done is None:
                item["state"] = ("gone" if _place_in(change, written, now)
                                 is None else "stands")
            elif done.get("action") == CHANGED:
                item.update(state="changed",
                            lines=_own_words(done, user_id, now) or [],
                            can_undo=_can_undo(done, latest))
            else:
                item.update(state="taken_out",
                            can_undo=_can_undo(done, latest))
            items.append(item)
    return items


# ── What the person does with one ────────────────────────────────────────

class ChangedSince(Exception):
    """The page no longer has these lines as Loore wrote them: nothing was
    changed."""


def _locked_latest(user_id, kind):
    """The page's latest version, locked, asked again under the lock (a
    version added between the two), as routes/artifacts does."""
    latest = UserArtifact.latest_for(user_id, kind)
    if latest is None:
        raise ChangedSince()
    latest = UserArtifact.query.filter_by(id=latest.id) \
        .populate_existing().with_for_update().one()
    newest = UserArtifact.latest_for(user_id, kind)
    if newest is None or newest.id != latest.id:
        raise ChangedSince()
    return latest


def _save(user, latest, text, source=None):
    """*text* as the person's own next version of the page. Its AI usage
    is the lowest of the latest version's, the account's default (which a
    Save on the page takes) and that of *source*, the version lines come
    back from: this page doesn't show the setting, so an action here
    never raises it."""
    ai_usage = min(latest.ai_usage, (source or latest).ai_usage,
                   user.default_ai_usage or "none",
                   key=_USAGE_ORDER.index)
    version = UserArtifact(
        user_id=user.id, kind=latest.kind, title=latest.title,
        description=latest.description, generated_by="user", tokens_used=0,
        ai_usage=ai_usage,
        unlicensed_input=latest.unlicensed_input)
    version.set_content(text)
    db.session.add(version)
    db.session.flush()
    return version


def _record(node_id, version_id, number, done):
    """Note *done* (None: undone) with the write that left *version_id*."""
    node = Node.query.filter_by(id=node_id).populate_existing() \
        .with_for_update().one()
    meta = _entries(node)
    for entry in meta:
        if (isinstance(entry, dict) and entry.get("name") == "update_artifact"
                and entry.get("artifact_id") == version_id):
            person = dict(entry.get(PERSON_KEY) or {})
            person.pop(str(number), None)
            if done is not None:
                person[str(number)] = done
            entry.pop(PERSON_KEY, None)
            if person:
                entry[PERSON_KEY] = person
            node.tool_calls_meta = json.dumps(meta)
            return


def act(node, user, version_id, number, action, text=None):
    """Do *action* with one change of *node*'s writes: "take_out" (its
    lines leave the page, or the old ones come back), "change" (*text*
    stands in their place) or "undo" (the page as it was before the
    person's last action here). Raises LookupError when the reply has no
    such change, ChangedSince when the page has changed there, or when
    this was done already (a second press, a retry). The caller
    commits."""
    version = stored_version(version_id, user.id)
    if version is None:
        raise LookupError("change")
    latest = _locked_latest(user.id, version.kind)
    # Read under the lock, with what another request has just done.
    db.session.refresh(node)
    write = next((w for w in _writes(node, user.id)
                  if w["version"].id == version_id), None)
    if write is None:
        raise LookupError("change")
    old_text, written = _texts(write)
    runs = changes_between(old_text, written)
    if not 0 <= number < len(runs):
        raise LookupError("change")
    change = runs[number]
    done = _done(write["entry"], number)
    if action == "undo":
        from backend.utils.artifact_versions import previous_version
        before = (previous_version(latest)
                  if done and _can_undo(done, latest) else None)
        if before is None:
            raise ChangedSince()
        _save(user, latest, before.get_content() or "", source=before)
        _record(node.id, version_id, number, None)
        return
    now = latest.get_content() or ""
    place = None if done else _place_in(change, written, now)
    if place is None:
        raise ChangedSince()
    if action == "take_out":
        new = change["old"]
        source = write["previous"] if _said(new) else None
    else:
        # The blank lines around the change stay as they are.
        first, end = _edges(change["new"])
        new = (change["new"][:first] + _trimmed(_lines(text))
               + change["new"][end:])
        source = None
    lines = _lines(now)
    lines[place[0]:place[1]] = new
    saved = _save(user, latest, "\n".join(lines), source=source)
    _record(node.id, version_id, number, {
        "action": TAKEN_OUT if action == "take_out" else CHANGED,
        "artifact_id": saved.id,
        "from": write["previous"].id if write["previous"] else None})


# ── What the thread's later turns are told ───────────────────────────────

def person_note(entry, user_id):
    """For the replayed answer to a write (llm_completion.
    _artifact_write_report): what the person did with it afterwards, so
    the model neither writes it again nor takes it for the page's text.
    "" when they did nothing. The lines quoted are the write's own, which
    the answer above it shows; none of a version kept away from AI."""
    from backend.utils.privacy import AI_ALLOWED
    done = entry.get(PERSON_KEY)
    if entry.get("status") != "success" or not isinstance(done, dict):
        return ""
    version = stored_version(entry.get("artifact_id"), user_id)
    if version is None:
        return ""
    notes = []
    for number in sorted(done, key=str):
        mark = _done(entry, number) or {}
        runs = []
        previous = stored_version(mark.get("from"), user_id)
        if version.ai_usage in AI_ALLOWED and (
                mark.get("from") is None
                or (previous is not None and previous.ai_usage in AI_ALLOWED)):
            runs = changes_between(
                (previous.get_content() or "") if previous else "",
                version.get_content() or "")
        if not str(number).isdigit() or int(number) >= len(runs):
            notes.append("The user then changed this page themselves.")
            continue
        change = runs[int(number)]
        words = "\n".join(_said(change["new"]) or _said(change["old"]))
        if mark.get("action") == CHANGED:
            did = "replaced these lines with their own words"
        elif change["type"] == "removed":
            did = "put these lines back"
        else:
            did = "took these lines out"
        notes.append(f"The user then {did}:\n{words}")
    if not notes:
        return ""
    return ("\n\n" + "\n".join(notes) + "\nLeave it as the user wants it: "
            "don't make this change again unless they ask for it.")
