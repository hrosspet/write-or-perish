"""An invented book for the tests of Alchemical Mode: a small manual on
keeping a garden. No real book, author or person; written for the tests."""
import json

SOURCE = {
    "slug": "garden",
    "title": "Keeping a Small Garden",
    "author": "the keeper of plot nine",
    "url": "https://example.org/garden",
    "licence_state": "agreed",
    "map_version": 1,
}
LOCKS = {
    "storm": {
        "title": "Staying out in bad weather",
        "why": "It asks for a night without sleep.",
        "opens_when": "You are well, and somebody knows where you are."},
    "ladder": {
        "title": "Work high up",
        "why": "People fall.",
        "opens_when": "Somebody holds the ladder."},
}
WARNINGS = "The keeper warns people with a bad back.\n"
NOTES = ("The keeper insists that nobody digs when the back hurts. "
         "He writes {user_profile} once, as a joke.")


def passage(key, position, section, title, demand, gist, **more):
    out = {
        "key": key, "position": position, "section": section,
        "section_title": title,
        "link": f"https://example.org/garden#s{section}",
        "demand": demand, "kind": more.pop("kind", "practice"),
        "gist": gist, "now": more.pop("now", f"asks about {title.lower()}"),
        "not_now": None, "try": None, "minutes": None, "before": [],
        "text": f"{gist} The keeper writes about {title.lower()} at length.",
        "shows": [],
    }
    out.update(more)
    return out


PASSAGES = [
    passage("s001.1", 1, 1, "On water", 1,
            "Water slowly, and only where something grows.",
            **{"try": "Water one bed in the evening and watch where the "
                      "water goes.",
               "minutes": [2, 5], "not_now": "it rains",
               "shows": [
                   {"words": "Water slowly, and only where something grows.",
                    "speaker": "the keeper", "aloud": True},
                   {"words": "My grandmother watered the path.",
                    "speaker": "a reader", "aloud": False}]}),
    passage("s001.2", 2, 1, "On water", 1,
            "A back that hurts while you carry water wants you to stop.",
            kind="warning"),
    passage("s002.1", 3, 2, "The corner you leave alone", 1,
            "A bed that is dug every week never settles.", kind="idea",
            shows=[{"words": "Leave one corner alone for a year.",
                    "speaker": "the keeper"}]),
    passage("s003.1", 4, 3, "Pruning", 2,
            "Cut the old wood, a little each week.", before=[1],
            **{"try": "Cut one old branch.", "minutes": [10, 20]}),
    passage("s004.1", 5, 4, "Grafting", 3,
            "Join two trees; it takes years of steady hands.",
            **{"try": "Join a twig to a wild tree."}),
    passage("s005.1", 6, 5, "The storm watch", 4,
            "Stay up with the garden through a whole storm.",
            not_now="you are ill", lock="storm",
            shows=[{"words": "Stay up with the garden",
                    "speaker": "the keeper"}],
            **{"try": "Stay up for one storm."}),
    # The short practices of a book: section 1000, the name in front.
    passage("x001", 7, 1000, "short practices", 1,
            "sit on the bench: Sit where you see all beds, and leave them "
            "as they are.", now="there is always one more bed to do",
            not_now="it is dark",
            **{"try": "Sit on the bench.", "minutes": [1, 5]}),
    passage("x002", 8, 1000, "short practices", 1,
            "greet the hedge: Say good morning to what grows at the edge.",
            now="the first minute outside", text="Greet the hedge"),
]


def write_package(folder, source=None, passages=None, notes=NOTES,
                  locks=LOCKS):
    """The folder `flask alchemy-import-source` reads."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "source.json").write_text(
        json.dumps({**SOURCE, **(source or {})}), encoding="utf-8")
    if notes is not None:
        (folder / "notes.md").write_text(notes, encoding="utf-8")
        (folder / "warnings.md").write_text(WARNINGS, encoding="utf-8")
    if locks is not None:
        (folder / "locks.json").write_text(json.dumps(locks),
                                           encoding="utf-8")
    (folder / "passages.jsonl").write_text(
        "".join(json.dumps(p, ensure_ascii=False) + "\n"
                for p in (PASSAGES if passages is None else passages)),
        encoding="utf-8")
    return folder


def met(path, passage, meeting_id=1):
    """The step of a passage the guide opened and spoke about."""
    from backend.utils.alchemy import record_opened
    step = record_opened(path, passage, None, meeting_id)
    step.state = "met"
    return step


def add_garden(owner_id=None, **fields):
    """The garden as rows, without the importer."""
    from backend.extensions import db
    from backend.models import AlchemyPassage, AlchemySource
    source = AlchemySource(
        owner_id=owner_id, kind="own" if owner_id else "book",
        slug=None if owner_id else fields.pop("slug", "garden"),
        licence_state=None if owner_id else fields.pop(
            "licence_state", "agreed"),
        status=fields.pop("status", "ready"),
        locks=None if owner_id else LOCKS,
        notes=None if owner_id else NOTES,
        warnings=None if owner_id else WARNINGS.strip(),
        map_version=1, word_count=100)
    source.set_names(fields.pop("title", SOURCE["title"]),
                     SOURCE["author"], SOURCE["url"])
    for name, value in fields.items():
        setattr(source, name, value)
    db.session.add(source)
    db.session.flush()
    if owner_id:
        source.slug = f"own-{source.id}"
    key = source.data_key()
    for p in PASSAGES:
        row = AlchemyPassage(
            source_id=source.id, key=p["key"], position=p["position"],
            section=str(p["section"]), link=p["link"], demand=p["demand"],
            kind=p["kind"], lock=None if owner_id else p.get("lock"))
        row.fill(key, section_title=p["section_title"], text=p["text"],
                 shows=p["shows"],
                 card={k: p[k] for k in ("gist", "now", "not_now", "try",
                                         "minutes", "before")})
        db.session.add(row)
    db.session.commit()
    return source
