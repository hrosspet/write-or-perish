"""The pool of public people (INTRODUCTIONS_V1): what people said in
public, as short facts that each rest on one post.

An introduction (utils/introductions.py) joins something in a Loore
user's life with something in another person's. The other side comes from
the Community Archive: people whose posts are public there. For each of
them the pool keeps 6 to 16 facts (prompts/public_person_facts.txt), each
with the post it rests on. It keeps no profile, no judgement of character
and nothing about health, love life, religion, politics or money trouble:
the prompt leaves those out, and a fact whose post the archive no longer
holds is not used (introductions.still_public).

Building the pool reads tens of thousands of posts, so it runs away from
the web server (backend/scripts/public_people.py build, on the machine
that holds the archive's export) and writes a JSONL file. The server only
imports the file (``import_rows``). A person who asked to be left out
(PublicPerson.excluded_at) stays out whatever a later file says.
"""
import json
import logging
import pathlib
import re
from datetime import datetime

log = logging.getLogger(__name__)

SOURCE_COMMUNITY_ARCHIVE = "community_archive"
KINDS = ("making", "seeking", "stuck", "has", "been_through")
SKIPS = ("under_18", "not_a_person", "asks_to_be_left_alone")

# INTRODUCED NUMBERS (heuristics, 2026-12-22).
# Posts are read from the last 18 months: an introduction must rest on
# what the person's life is now.
MONTHS_READ = 18
# About 30,000 tokens of posts per person, the newest first when there
# are more: a small model reads that for a third of a cent.
MAX_POST_CHARS = 110_000
# A reply of a few words states nothing on its own.
MIN_POST_CHARS = 40
MAX_ONE_POST_CHARS = 1200
# Fewer facts than this and there is nothing to meet: the person is left
# out of the pool.
MIN_FACTS = 4
MAX_FACTS = 16
MAX_FACT_CHARS = 260
MAX_OUTPUT_TOKENS = 6000

FACTS_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["skip", "facts"],
    "properties": {
        "skip": {"type": ["string", "null"], "enum": [*SKIPS, None]},
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "text", "n"],
                "properties": {
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "text": {"type": "string"},
                    "n": {"type": "integer"},
                },
            },
        },
    },
}

CHECK_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["drop"],
    "properties": {"drop": {"type": "array", "items": {"type": "integer"}}},
}

_LEADING_MENTIONS = re.compile(r"^(?:@\w{1,20}\s+)+")
_LINKS = re.compile(r"https?://t\.co/\w+")


def prompt_text(name="public_person_facts"):
    path = (pathlib.Path(__file__).resolve().parents[1]
            / "prompts" / f"{name}.txt")
    return path.read_text()


def clean_post(text):
    """A post as the model and the page show it: without the mentions a
    reply starts with and without bare t.co links."""
    text = _LEADING_MENTIONS.sub("", (text or "").strip())
    text = _LINKS.sub("", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def pick_posts(rows):
    """The posts to read, oldest first: *rows* are (tweet_id, 'YYYY-MM-DD',
    text) in any order. Reposts and very short replies are left out. When
    there are more than fit, half of the room goes to the newest and half
    to the longest of the rest, so that somebody who posts all day is not
    known by their last three weeks."""
    posts = []
    for tweet_id, day, text in sorted(rows, key=lambda r: (r[1], r[0]),
                                      reverse=True):
        if (text or "").startswith("RT @"):
            continue
        text = clean_post(text)
        if len(text) >= MIN_POST_CHARS:
            posts.append((str(tweet_id), day, text[:MAX_ONE_POST_CHARS]))

    def fill(candidates, room):
        taken = []
        for post in candidates:
            size = len(post[2]) + 20
            if size > room:
                break
            room -= size
            taken.append(post)
        return taken, room

    newest, room = fill(posts, MAX_POST_CHARS // 2)
    rest = sorted(posts[len(newest):], key=lambda p: -len(p[2]))
    longest, _ = fill(rest, room + MAX_POST_CHARS // 2)
    return sorted(newest + longest, key=lambda p: (p[1], p[0]))


def messages_for(posts):
    listing = "\n".join(
        f"[{i}] {day} {text}".replace("\r", " ")
        for i, (_tid, day, text) in enumerate(posts, 1))
    return [{"role": "system", "content": prompt_text().rstrip()},
            {"role": "user", "content": "# The posts\n\n" + listing}]


def parse_facts(content, posts):
    """(skip, facts) from the model's answer. A fact is kept only when it
    names a post that was in the list, once per post, within the lengths;
    the quote is the post itself, never the model's copy of it."""
    data = json.loads(content or "")
    skip = data.get("skip")
    if skip in SKIPS:
        return skip, []
    facts, used = [], set()
    for item in data.get("facts") or []:
        n, text = item.get("n"), (item.get("text") or "").strip()
        if (not isinstance(n, int) or not 1 <= n <= len(posts)
                or n in used or item.get("kind") not in KINDS
                or not text or len(text) > MAX_FACT_CHARS):
            continue
        used.add(n)
        tweet_id, day, quote = posts[n - 1]
        facts.append({"kind": item["kind"], "text": text,
                      "tweet_id": tweet_id, "date": day, "quote": quote})
    return None, facts[:MAX_FACTS]


def drop_private(facts, complete):
    """The facts that may be shown to a stranger. The first request is told
    to leave out health, love life, religion and the rest, and sometimes
    does not (2026-12-22: about one fact in forty), so a second request
    looks for nothing else. An answer that cannot be read raises: a person
    whose facts were not checked never enters the pool."""
    if not facts:
        return []
    listing = "\n".join(f"[{i}] {f['text']}\n    post: {f['quote']}"
                        for i, f in enumerate(facts, 1))
    answer = complete(
        [{"role": "system",
          "content": prompt_text("public_person_check").rstrip()},
         {"role": "user", "content": listing}], CHECK_SCHEMA, 3000)
    drop = set(json.loads(answer or "")["drop"])
    return [f for i, f in enumerate(facts, 1) if i not in drop]


def read_person(rows, complete):
    """The pool's entry for one person: *complete(messages, schema,
    max_tokens)* returns the model's text. Returns {"skip": why} or
    {"facts": [...], "from": day, "until": day}."""
    posts = pick_posts(rows)
    if len(posts) < 15:
        return {"skip": "too_few_posts"}
    skip, facts = parse_facts(
        complete(messages_for(posts), FACTS_SCHEMA, MAX_OUTPUT_TOKENS), posts)
    if skip:
        return {"skip": skip}
    facts = drop_private(facts, complete)
    if len(facts) < MIN_FACTS:
        return {"skip": "too_few_facts"}
    return {"facts": facts, "from": posts[0][1], "until": posts[-1][1]}


# ── The server's side ───────────────────────────────────────────────────

def _valid_fact(fact):
    return (isinstance(fact, dict) and fact.get("kind") in KINDS
            and all(isinstance(fact.get(k), str) and fact[k].strip()
                    for k in ("text", "tweet_id", "date", "quote"))
            and fact["tweet_id"].isdigit())


def import_rows(rows):
    """Put the build's rows into the pool; a row replaces what the pool
    held of that person. Returns the counts. A person who is excluded
    stays excluded and gets no new facts. Commits."""
    from backend.extensions import db
    from backend.models import PublicPerson
    counts = {"new": 0, "updated": 0, "skipped": 0, "excluded": 0}
    for row in rows:
        account_id = str(row.get("account_id") or "")
        facts = [f for f in (row.get("facts") or []) if _valid_fact(f)]
        if (not account_id.isdigit() or not row.get("handle")
                or len(facts) < MIN_FACTS):
            counts["skipped"] += 1
            continue
        person = PublicPerson.query.filter_by(
            source=SOURCE_COMMUNITY_ARCHIVE, account_id=account_id).first()
        if person is not None and person.excluded_at is not None:
            counts["excluded"] += 1
            continue
        counts["updated" if person is not None else "new"] += 1
        if person is None:
            person = PublicPerson(source=SOURCE_COMMUNITY_ARCHIVE,
                                  account_id=account_id)
            db.session.add(person)
        person.handle = str(row["handle"])[:64]
        person.display_name = (row.get("display_name") or "")[:128] or None
        person.facts = facts[:MAX_FACTS]
        person.built_by = (row.get("model") or "")[:64] or None
        person.built_at = datetime.utcnow()
    db.session.commit()
    return counts


def exclude(person, why):
    """Take *person* out of the pool for good: their facts are deleted,
    the row stays so that a later import cannot bring them back. The
    caller commits."""
    person.excluded_at = person.excluded_at or datetime.utcnow()
    person.excluded_why = (why or "")[:32] or None
    person.facts = []


def pool_query():
    from backend.models import PublicPerson
    return PublicPerson.query.filter(PublicPerson.excluded_at.is_(None))
