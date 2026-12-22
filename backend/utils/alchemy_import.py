"""Import a book for Alchemical Mode (A.230) from a folder prepared
outside the repository: `flask alchemy-import-source <folder>`. The format
is described in docs/ALCHEMICAL-MODE.md, "The folder of a book".

An import of the same slug replaces the book in one transaction. A passage
that is there again under its key stays the same row, so the steps of the
people who met it stay; one that is gone leaves only the steps that hold a
person's own words. Messages name files, lines and keys, never the text.
"""
import json
import os
import re

from backend.extensions import db
from backend.models import AlchemyPassage, AlchemySource, AlchemyStep

LICENCES = ("private_trial", "agreed", "open")
KINDS = ("practice", "how", "idea", "warning", "dialogue", "orientation",
         "list")
DEMANDS = (1, 2, 3, 4)
MOST_SHOWS = 3
PROBLEMS_SHOWN = 20

# 32 characters: "my-instructions-<slug>" is an artifact's name (48).
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,23}")
_LOCK = re.compile(r"[a-z][a-z0-9-]{0,23}")
MOST_LOCKS = 6
LOCK_FIELDS = ("title", "why", "opens_when")
_SOURCE_FIELDS = {"slug", "title", "author", "url", "licence_state",
                  "warnings_url", "map_version"}
_PASSAGE_FIELDS = {"key", "position", "section", "section_title", "link",
                   "demand", "kind", "lock", "gist", "now", "not_now", "try",
                   "minutes", "before", "text", "shows", "map_gist",
                   "map_now"}
_SHOW_FIELDS = {"words", "speaker", "aloud"}
CARD_FIELDS = ("gist", "now", "not_now", "try", "minutes", "before")
# The short form of a card for the map, and the most characters of each: a
# map of 1,700 cards is read with every reply. Stored only where a passage
# has it.
MAP_FIELDS = {"map_gist": 300, "map_now": 150}


class ImportRefused(Exception):
    """The folder is not a book this can import: *problems*, one line
    each."""

    def __init__(self, problems):
        super().__init__(f"{len(problems)} problem(s)")
        self.problems = problems


def _is_link(value):
    return isinstance(value, str) and re.match(r"https?://\S+$", value)


def _is_text(value):
    return isinstance(value, str) and bool(value.strip())


def _optional_text(value):
    return value is None or isinstance(value, str)


def _whole(value):
    return isinstance(value, int) and not isinstance(value, bool)


def valid_minutes(value):
    """[from, to], both positive numbers, or None."""
    return value is None or (
        isinstance(value, list) and len(value) == 2
        and all(isinstance(m, (int, float)) and not isinstance(m, bool)
                and m > 0 for m in value) and value[0] <= value[1])


def _read_source(folder):
    path = os.path.join(folder, "source.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        raise ImportRefused(["source.json: not there"])
    except ValueError:
        raise ImportRefused(["source.json: not JSON"])
    if not isinstance(data, dict):
        raise ImportRefused(["source.json: not a JSON object"])
    data.setdefault("map_version", 1)
    data.setdefault("licence_state", "private_trial")
    bad = [f"source.json: unknown field {k}"
           for k in sorted(set(data) - _SOURCE_FIELDS)]
    slug = data.get("slug")
    if (not isinstance(slug, str) or not _SLUG.fullmatch(slug)
            or slug.startswith("own-")):
        bad.append("source.json: slug must be lowercase letters, digits and "
                   "dashes, 32 at most, and not begin with own-")
    if not _is_text(data.get("title")):
        bad.append("source.json: title is missing")
    if not _optional_text(data.get("author")):
        bad.append("source.json: author must be text")
    for name in ("url", "warnings_url"):
        if data.get(name) is not None and not _is_link(data[name]):
            bad.append(f"source.json: {name} must be a web address")
    if data["licence_state"] not in LICENCES:
        bad.append("source.json: licence_state must be one of "
                   + ", ".join(LICENCES))
    if not _whole(data["map_version"]) or data["map_version"] < 1:
        bad.append("source.json: map_version must be a whole number from 1")
    if bad:
        raise ImportRefused(bad)
    return data


def _read_locks(folder):
    """The locks of the book, in the file's order; none without a file."""
    text = _read_text(folder, "locks.json")
    if text is None:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        raise ImportRefused(["locks.json: not JSON"])
    if not isinstance(data, dict):
        raise ImportRefused(["locks.json: not a JSON object"])
    bad = [f"locks.json: {MOST_LOCKS} locks at most"] \
        if len(data) > MOST_LOCKS else []
    for name, lock in data.items():
        if not _LOCK.fullmatch(name):
            bad.append("locks.json: a name must be lowercase letters, digits "
                       "and dashes, 24 at most")
        elif (not isinstance(lock, dict) or set(lock) != set(LOCK_FIELDS)
                or not all(_is_text(v) for v in lock.values())):
            bad.append(f"locks.json, {name}: needs "
                       + ", ".join(LOCK_FIELDS) + ", and nothing else")
    if bad:
        raise ImportRefused(bad)
    return {name: {f: lock[f].strip() for f in LOCK_FIELDS}
            for name, lock in data.items()}


def _passage_problems(p, locks):
    if not isinstance(p, dict):
        return ["not a JSON object"]
    bad = [f"unknown field {k}" for k in sorted(set(p) - _PASSAGE_FIELDS)]
    if not isinstance(p.get("key"), str) or not _KEY.fullmatch(p["key"]):
        bad.append("key is missing or not a short name")
    if not _whole(p.get("position")):
        bad.append("position must be a whole number")
    section = p.get("section")
    if section is not None and not _whole(section) and not (
            _is_text(section) and len(section) <= 32):
        bad.append("section must be a number or a short name")
    if not _is_text(p.get("section_title")):
        bad.append("section_title is missing")
    if p.get("link") is not None and not _is_link(p["link"]):
        bad.append("link must be a web address")
    if p.get("demand") not in DEMANDS or not _whole(p["demand"]):
        bad.append("demand must be 1, 2, 3 or 4")
    if p.get("kind") not in KINDS:
        bad.append("kind must be one of " + ", ".join(KINDS))
    if p.get("lock") is not None and p["lock"] not in locks:
        bad.append("lock is not in locks.json")
    for name in ("gist", "text"):
        if not _is_text(p.get(name)):
            bad.append(f"{name} is missing")
    for name in ("now", "not_now", "try"):
        if not _optional_text(p.get(name)):
            bad.append(f"{name} must be text or null")
    for name, most in MAP_FIELDS.items():
        if not _optional_text(p.get(name)):
            bad.append(f"{name} must be text or null")
        elif len((p.get(name) or "").strip()) > most:
            bad.append(f"{name} is longer than {most} characters")
    if not valid_minutes(p.get("minutes")):
        bad.append("minutes must be [from, to] or null")
    before = p.get("before")
    if before is not None and not (isinstance(before, list) and all(
            _whole(b) or _is_text(b) for b in before)):
        bad.append("before must be a list of sections")
    shows = p.get("shows")
    if shows is not None and not (
            isinstance(shows, list) and len(shows) <= MOST_SHOWS
            and all(isinstance(s, dict) and _is_text(s.get("words"))
                    and _optional_text(s.get("speaker"))
                    and isinstance(s.get("aloud"), (bool, type(None)))
                    and not set(s) - _SHOW_FIELDS for s in shows)):
        bad.append(f"shows must be up to {MOST_SHOWS} of "
                   "{words, speaker, aloud}")
    return bad


def _read_passages(folder, locks):
    path = os.path.join(folder, "passages.jsonl")
    if not os.path.exists(path):
        raise ImportRefused(["passages.jsonl: not there"])
    out, bad, keys = [], [], set()
    with open(path, encoding="utf-8") as f:
        for number, line in enumerate(f, 1):
            if not line.strip():
                continue
            where = f"passages.jsonl, line {number}"
            try:
                p = json.loads(line)
            except ValueError:
                bad.append(f"{where}: not JSON")
                continue
            problems = _passage_problems(p, locks)
            if not problems and p["key"] in keys:
                problems = [f"key {p['key']} is there twice"]
            bad += [f"{where}: {x}" for x in problems]
            if not problems:
                keys.add(p["key"])
                out.append(p)
    if not out and not bad:
        bad = ["passages.jsonl: empty"]
    if bad:
        raise ImportRefused(bad)
    return out


def _read_text(folder, name):
    """The text of a file that may be missing, or None."""
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return f.read().strip() or None


def read_folder(folder):
    """(source fields, with the texts of notes.md and warnings.md under
    "notes" and "warnings", and "locks"; passages) of a book's folder;
    ImportRefused with every problem of the first file that has any."""
    source = _read_source(folder)
    source["notes"] = _read_text(folder, "notes.md")
    source["warnings"] = _read_text(folder, "warnings.md")
    source["locks"] = _read_locks(folder)
    return source, _read_passages(folder, source["locks"])


def _loose(text):
    return "".join(ch for ch in text.lower() if ch.isalnum())


def not_in_text(passages):
    """Keys of passages with a line to show that is not in their text
    (letters and digits compared): worth a look before --apply."""
    return [p["key"] for p in passages
            if any(_loose(s["words"]) not in _loose(p["text"])
                   for s in p.get("shows") or ())]


def _state_of(row):
    return (row.position, row.section, row.section_title, row.link,
            row.demand, row.kind, row.lock, row.card, row.text, row.shows)


def _card_of(p):
    """The card of a passage as it is stored."""
    return {**{k: p.get(k) for k in CARD_FIELDS},
            **{k: p[k].strip() for k in MAP_FIELDS
               if (p.get(k) or "").strip()}}


def _shared_of(source):
    """What of the book's row is in the guide's shared instructions. The
    order of the locks counts: it is the order of their lines."""
    return (source.notes, source.title, source.author,
            json.dumps(source.locks or {}))


def _drop_passages(rows):
    """Take passages out of a book people may be walking through: the
    steps that hold a person's words stay without the passage, the others
    go. Returns (steps kept, steps deleted)."""
    ids = [r.id for r in rows]
    kept = gone = 0
    for start in range(0, len(ids), 500):
        steps = AlchemyStep.query.filter(
            AlchemyStep.passage_id.in_(ids[start:start + 500]))
        kept += steps.filter(AlchemyStep.my_words_stored.isnot(None)).update(
            {AlchemyStep.passage_id: None}, synchronize_session=False)
        gone += AlchemyStep.query.filter(
            AlchemyStep.passage_id.in_(ids[start:start + 500])).delete(
            synchronize_session=False)
        AlchemyPassage.query.filter(
            AlchemyPassage.id.in_(ids[start:start + 500])).delete(
            synchronize_session=False)
    db.session.expire_all()
    return kept, gone


def store(source_data, passages):
    """Write the book; the caller commits, or rolls back after a dry run.
    Returns a report of counts."""
    source = AlchemySource.query.filter_by(
        slug=source_data["slug"]).with_for_update().first()
    created = source is None
    if created:
        source = AlchemySource(slug=source_data["slug"], kind="book",
                               map_version=0)
    earlier_version = source.map_version
    before = None if created else _shared_of(source)
    source.set_names(source_data["title"].strip(),
                     (source_data.get("author") or "").strip() or None,
                     source_data.get("url"))
    source.licence_state = source_data["licence_state"]
    source.locks = source_data.get("locks") or None
    source.notes = source_data.get("notes")
    source.warnings = source_data.get("warnings")
    source.warnings_url = source_data.get("warnings_url")
    source.status, source.status_text = "ready", None
    source.word_count = sum(len(p["text"].split()) for p in passages)
    source.deleted_at = None
    db.session.add(source)
    db.session.flush()

    rows = {r.key: r for r in AlchemyPassage.query.filter_by(
        source_id=source.id)}
    new = changed = 0
    for p in passages:
        row = rows.pop(p["key"], None)
        was = _state_of(row) if row is not None else None
        if row is None:
            row = AlchemyPassage(source_id=source.id, key=p["key"])
            db.session.add(row)
            new += 1
        section = p.get("section")
        row.position = p["position"]
        row.section = str(section).strip() if section is not None else None
        row.link, row.demand, row.kind = p.get("link"), p["demand"], p["kind"]
        row.lock = p.get("lock")
        row.fill(None, section_title=p["section_title"].strip(),
                 text=p["text"].strip(), shows=p.get("shows") or [],
                 card=_card_of(p))
        if was is not None and _state_of(row) != was:
            changed += 1
    db.session.flush()
    kept, gone = _drop_passages(list(rows.values()))
    source = db.session.get(AlchemySource, source.id)
    if (new or changed or rows
            or before != _shared_of(source)
            or source_data["map_version"] > earlier_version):
        # The guide's shared instructions are cached by this number.
        source.map_version = max(source_data["map_version"],
                                 earlier_version + 1)
    db.session.flush()
    return {"source": source, "created": created, "passages": len(passages),
            "new": new, "changed": changed, "removed": len(rows),
            "steps_kept": kept, "steps_deleted": gone}


def report_lines(report, passages, apply):
    """What the command prints: counts, sizes and keys."""
    from backend.utils.alchemy_guide import shared_block
    from backend.utils.tokens import approximate_token_count
    source = report["source"]
    by_demand = {d: sum(1 for p in passages if p["demand"] == d)
                 for d in DEMANDS}
    verb = ("Added" if report["created"] else "Replaced") if apply else (
        "Would add" if report["created"] else "Would replace")
    yield (f"{verb} {source.slug}: {report['passages']} passages, "
           f"{source.word_count} words, licence {source.licence_state}, "
           f"map version {source.map_version}.")
    yield "By demand: " + ", ".join(
        f"{d}: {n}" for d, n in by_demand.items()) + "."
    if source.locks:
        yield "Locked: " + ", ".join(
            f"{name}: {sum(1 for p in passages if p.get('lock') == name)}"
            for name in source.locks) + "."
    if not report["created"]:
        yield (f"Passages new {report['new']}, changed {report['changed']}, "
               f"gone {report['removed']}; steps of people that go with "
               f"them {report['steps_deleted']}, kept for their own words "
               f"{report['steps_kept']}.")
    size = approximate_token_count(shared_block(source))
    yield f"The guide's shared instructions: {size} tokens, roughly."
    odd = not_in_text(passages)
    if odd:
        yield ("A line to show is not in the passage's text: "
               + ", ".join(odd[:PROBLEMS_SHOWN])
               + (f" and {len(odd) - PROBLEMS_SHOWN} more"
                  if len(odd) > PROBLEMS_SHOWN else "") + ".")
    if source.licence_state == "private_trial":
        yield "private_trial: admins only are offered it."
    if not apply:
        yield "Nothing was changed. Run it again with --apply."
