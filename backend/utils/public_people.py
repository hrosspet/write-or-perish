"""The pool of public people (INTRODUCTIONS_V1): what people said in
public, as short facts that each rest on one post.

An introduction (utils/introductions.py) joins something in a Loore
user's life with something in another person's. The other side comes from
the Community Archive: people whose posts are public there. For each of
them the pool keeps 6 to 20 facts (prompts/public_person_facts.txt), each
with the post it rests on. It keeps no profile, no judgement of character
and nothing about health, love life, religion, politics or money trouble:
the prompt leaves those out.

A fact is used only while its post is public. ``drop_gone_facts`` looks
the posts up in the server's cached copy of the archive's current export
and drops the facts of the ones that are gone: for the whole pool
(``refresh_pool``) after an import and when the archive's refresh brings
in a new export, for the chosen people before an introduction is stored, and
for an introduction's own posts before a message is drafted or a page is
made (utils/introduction_jobs.py). A server without a copy of the export
cannot look anything up: it uses the quotes stored at the build, and the
pool is then as current as the last import.

Building the pool reads tens of thousands of posts, so it runs away from
the web server (backend/scripts/public_people.py build, on the machine
that holds the archive's export) and writes a JSONL file. The server only
imports the file (``import_rows``). A person who asked to be left out
(PublicPerson.excluded_at) stays out whatever a later file says.
"""
import collections
import heapq
import html
import json
import logging
import math
import pathlib
import re
from datetime import datetime

log = logging.getLogger(__name__)

SOURCE_COMMUNITY_ARCHIVE = "community_archive"
KINDS = ("making", "seeking", "stuck", "has", "been_through")
SKIPS = ("under_18", "not_a_person", "asks_to_be_left_alone")
# The ones that leave a person out for good, not only until a later build.
LEAVE_OUT_SKIPS = ("under_18", "asks_to_be_left_alone")

# INTRODUCED NUMBERS (heuristics, 2026-12-22).
# Posts of the last six years: the newest show what the person's life is
# now, the older ones what they have done for years (each fact keeps its
# date).
MONTHS_READ = 72
# About 30,000 tokens of posts per person, the newest first when there
# are more: a small model reads that for a third of a cent.
MAX_POST_CHARS = 110_000
# A reply of a few words states nothing on its own.
MIN_POST_CHARS = 40
MAX_ONE_POST_CHARS = 1200
# Fewer facts than this and there is nothing to meet: the person is left
# out of the pool.
MIN_FACTS = 4
MAX_FACTS = 20
# Posts looked up for each known topic of a person (pick_posts).
POSTS_PER_TOPIC = 4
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

# What the second request looks for. Each dropped fact needs its reason and
# the words that show it: asked for bare numbers, the model dropped a
# quarter of all facts, music and baking among them (2026-12-22).
CHECKED_FOR = ("health", "love", "belief", "trouble", "child", "address",
               "name", "not_theirs")
CHECK_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["checked"],
    "properties": {"checked": {"type": "array", "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["n", "words", "why"],
        "properties": {"n": {"type": "integer"},
                       "words": {"type": "string"},
                       "why": {"type": "string",
                               "enum": [*CHECKED_FOR, "fine"]}}}}},
}

_LEADING_MENTIONS = re.compile(r"^(?:@\w{1,20}\s+)+")
_WORD = re.compile(r"[^\W\d_]+")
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


def _words(text):
    return {w for w in _WORD.findall(text.lower()) if len(w) > 3}


def posts_about(topics, posts):
    """The posts that say most about each of *topics* (sentences), the best
    of every topic before the second best of any: a plain word match,
    rare words counting more."""
    topics = [t for t in (_words(t) for t in topics) if t]
    known = set().union(*topics) if topics else set()
    holds = [_words(p[2]) & known for p in posts]
    seen = collections.Counter(w for h in holds for w in h)
    weight = {w: math.log(1 + len(posts) / n) for w, n in seen.items()}
    ranked = []
    for topic in topics:
        scored = []
        for i, held in enumerate(holds):
            both = held & topic
            if len(both) >= 2:
                scored.append((sum(weight[w] for w in both), i))
        ranked.append([i for _, i in heapq.nlargest(POSTS_PER_TOPIC, scored)])
    order = dict.fromkeys(r[n] for n in range(POSTS_PER_TOPIC)
                          for r in ranked if len(r) > n)
    return [posts[i] for i in order]


def pick_posts(rows, topics=()):
    """The posts to read, oldest first: *rows* are (tweet_id, 'YYYY-MM-DD',
    text) in any order. Reposts and very short replies are left out. When
    there are more than fit, a third of the room goes to the newest, half
    to posts about *topics* and what is left to the longest of the rest:
    somebody who posts all day is not known by their last three weeks, and
    the work of ten years is often told in short posts (2026-12-22: without
    the topics a scholar of old texts was known by their furniture).
    *topics* are only used to find posts; the model does not see them."""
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

    newest, left = fill(posts, MAX_POST_CHARS // 3)
    rest = posts[len(newest):]
    about, left = fill(posts_about(topics, rest) if rest else [],
                       left + MAX_POST_CHARS // 2)
    taken = {p[0] for p in about}
    longest, _ = fill(sorted((p for p in rest if p[0] not in taken),
                             key=lambda p: -len(p[2])),
                      left + MAX_POST_CHARS // 6)
    return sorted(newest + about + longest, key=lambda p: (p[1], p[0]))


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
    looks for nothing else. It answers for every fact, with the most private
    words first and the verdict after them: asked only for the bad ones, it
    missed side remarks in long posts (16 of 500 facts). A fact without a
    verdict is dropped, and an answer that cannot be read raises: nothing
    unchecked enters the pool."""
    if not facts:
        return []
    listing = "\n".join(f"[{i}] {f['text']}\n    post: {f['quote']}"
                        for i, f in enumerate(facts, 1))
    answer = complete(
        [{"role": "system",
          "content": prompt_text("public_person_check").rstrip()},
         {"role": "user", "content": listing}], CHECK_SCHEMA, 5000)
    verdicts = {}
    for entry in json.loads(answer or "")["checked"]:
        verdicts.setdefault(entry["n"], set()).add(entry["why"])
    return [f for i, f in enumerate(facts, 1) if verdicts.get(i) == {"fine"}]


def read_person(rows, complete, topics=()):
    """The pool's entry for one person: *complete(messages, schema,
    max_tokens)* returns the model's text. Returns {"skip": why} or
    {"facts": [...], "from": day, "until": day}."""
    posts = pick_posts(rows, topics)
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


def _plain(text):
    """The archive holds posts and names as X writes them, "&amp;" for
    "&": decoded once, here, where what the pages show is stored."""
    return html.unescape(text)


def import_rows(rows):
    """Put the build's rows into the pool; a row replaces what the pool
    held of that person. Returns the counts. Commits.

    A person who is excluded stays excluded and gets no new facts. A
    newer build can also take a person out: a row that says they are a
    minor or ask to be left alone (LEAVE_OUT_SKIPS) excludes them, also
    when the pool has never held them, so that no later file brings them
    in; a row with any other "skip", or with too few usable facts, clears
    the facts the pool held, and they are out until a later row has
    enough."""
    from backend.extensions import db
    from backend.models import PublicPerson
    counts = {"new": 0, "updated": 0, "cleared": 0, "skipped": 0,
              "left_out": 0, "excluded": 0}
    for row in rows:
        account_id = str((row if isinstance(row, dict) else {}).get(
            "account_id") or "")
        if not account_id.isdigit():
            counts["skipped"] += 1
            continue
        # Locked: they may ask to be left out at this moment.
        person = PublicPerson.query.filter_by(
            source=SOURCE_COMMUNITY_ARCHIVE, account_id=account_id
        ).populate_existing().with_for_update(key_share=True).first()
        if person is not None and person.excluded_at is not None:
            counts["excluded"] += 1
            continue
        skip = row.get("skip")
        facts = [] if skip else [f for f in (row.get("facts") or [])
                                 if _valid_fact(f)]
        leave_out = skip in LEAVE_OUT_SKIPS
        if not leave_out and (len(facts) < MIN_FACTS
                              or not row.get("handle")):
            if person is not None and person.facts:
                person.facts = None
                counts["cleared"] += 1
            else:
                counts["skipped"] += 1
            continue
        known = person is not None
        if not known:
            person = PublicPerson(source=SOURCE_COMMUNITY_ARCHIVE,
                                  account_id=account_id)
            db.session.add(person)
        person.handle = str(row.get("handle") or "")[:64]
        if leave_out:
            exclude(person, skip)
            counts["left_out"] += 1
            continue
        counts["updated" if known else "new"] += 1
        person.display_name = _plain(
            row.get("display_name") or "")[:128] or None
        person.facts = [{**f, "text": _plain(f["text"]),
                         "quote": _plain(f["quote"])}
                        for f in facts[:MAX_FACTS]]
        person.built_by = (row.get("model") or "")[:64] or None
        person.built_at = datetime.utcnow()
    db.session.commit()
    return counts


def exclude(person, why, introduction_id=None):
    """Take *person* out of the pool for good: their facts are deleted,
    the row stays so that a later import cannot bring them back. *why* and
    *introduction_id* (whose page asked for it) stay with it, so that a
    wrong one can be found and undone (``include``).

    What was written about them goes too, for every user: an introduction
    is deleted; one the user wrote to them about is emptied and stays as
    "left_out" (Introduction), so that the user knows; the copies in
    private entries go (introduction_notes.forget). The one page that
    asked for it keeps its link, which then shows the confirmation only.
    Of the person only the account's id and handle are left. The caller
    holds the person's row and commits.

    The introductions are locked and read as they are now: a user may be
    saving a message or a page about the person at this moment. The order
    is always the person, then the introductions; and a person is locked
    with key_share, because saving an introduction checks that its person
    exists, which a full lock would make wait for this transaction."""
    from backend.extensions import db
    from backend.models import Introduction
    from backend.utils.hidden_rows import including_hidden_rows
    person.excluded_at = person.excluded_at or datetime.utcnow()
    person.excluded_why = (why or "")[:32] or None
    person.excluded_introduction_id = introduction_id
    person.facts = person.display_name = None
    db.session.flush()
    # Also the ones a waiting "Delete all my content" hides: a restore
    # must not bring them back.
    with including_hidden_rows():
        shown = (Introduction.query.filter_by(public_person_id=person.id)
                 .order_by(Introduction.id).populate_existing()
                 .with_for_update(of=Introduction).all())
    from backend.utils import introduction_notes
    introduction_notes.forget([i.id for i in shown])
    for introduction in shown:
        if introduction.state not in ("written", "left_out"):
            db.session.delete(introduction)
            continue
        introduction.state, introduction.state_at = "left_out", datetime.utcnow()
        for field in ("content", "message", "message_state", "message_error",
                      "message_started_at", "page", "page_made_at", "reason",
                      "note", "answer_note", "posts_export_id"):
            setattr(introduction, field, None)
        if introduction.answer != "leave_out":
            introduction.page_token = None
            introduction.answer = introduction.answered_at = None


def include(person):
    """Undo ``exclude``: the exclusion is lifted, nothing else. The facts
    come back with the next import; what was deleted or emptied for a user
    does not, and nobody is shown to the same user twice. The caller
    commits."""
    person.excluded_at = person.excluded_why = None
    person.excluded_introduction_id = None


def pool_query():
    """The people a search may read: not left out, and with facts."""
    from sqlalchemy import null
    from backend.models import PublicPerson
    return PublicPerson.query.filter(PublicPerson.excluded_at.is_(None),
                                     PublicPerson.facts.isnot(null()))


def posts_held(tweet_ids):
    """(held, export id): the ids of *tweet_ids* the archive's current
    export still holds, from the server's cached copy of it, and which
    export that is. (None, None) on a server without a copy: nothing can
    be looked up. A copy that cannot be read raises: a post that could
    not be looked up is not taken for a public one."""
    from flask import current_app
    from backend.utils import community_archive as ca
    snapshot = ca.snapshot_dir_for(current_app.config)
    export_id = ca.snapshot_export_id(snapshot)
    if export_id is None:
        return None, None
    return set(ca.fetch_tweets_by_id(snapshot, tweet_ids)), export_id


def current_export_id():
    """Which export the server's cached copy is, or None without one."""
    from flask import current_app
    from backend.utils import community_archive as ca
    return ca.snapshot_export_id(ca.snapshot_dir_for(current_app.config))


def drop_gone_facts(people):
    """Drop the facts of *people* whose post the archive's current export
    no longer holds; a person left with fewer than MIN_FACTS leaves the
    pool until a later import. Returns (the gone posts' ids, the export's
    id or None: nothing looked up). The caller commits."""
    held, export_id = posts_held(
        [f["tweet_id"] for p in people for f in p.facts or []])
    if held is None:
        return set(), None
    gone = {f["tweet_id"] for p in people for f in p.facts or []} - held
    _drop_facts(people, gone)
    return gone, export_id


def _drop_facts(people, gone):
    for person in people:
        facts = person.facts or []
        kept = [f for f in facts if f["tweet_id"] not in gone]
        if len(kept) < len(facts):
            person.facts = kept if len(kept) >= MIN_FACTS else None


def refresh_pool():
    """The same for the whole pool: after an import, and when a new export
    is there. Returns the number of facts dropped, or None without a copy
    of the export. Commits."""
    from backend.extensions import db
    from backend.models import PublicPerson
    posts = {p.id: [f["tweet_id"] for f in p.facts] for p in pool_query()}
    db.session.commit()
    held, _ = posts_held([t for ids in posts.values() for t in ids])
    if held is None:
        return None
    gone = {t for ids in posts.values() for t in ids} - held
    # The lookup takes seconds: the rows are read again under a lock, so
    # that somebody left out meanwhile does not get their facts back.
    _drop_facts(pool_query().filter(PublicPerson.id.in_(
        [i for i, ids in posts.items() if gone.intersection(ids)]))
        .order_by(PublicPerson.id).populate_existing()
        .with_for_update(key_share=True), gone)
    db.session.commit()
    return len(gone)
