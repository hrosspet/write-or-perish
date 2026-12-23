"""The news glean (NEWS_GLEAN_V1, experimental): Glean's twin for news.

"Glean news" attaches the 'read_news' prompt (backend/prompts/read_news.txt)
under the user's node and asks for a reply under it, a live call on the
same model Glean would use (llm_nodes._read_turn_model). The prompt
carries {news_items?days=1}: the completion task lists the last day of
articles the collector stored (utils/news_feeds.py, NewsItem), newest
first and as many as fit the prompt's budget, in place of the
placeholder, beside the user's profile and intentions. The model answers
in NEWS_FEED_SCHEMA, the tweet feed's fields (n, qt, relevance,
recommend) described for articles, and the picks become FeedPick rows
(kind 'news') on ExternalItem rows of the user's (NEWS_PICK_SOURCE, or
their saved clip of the same article), so the cards, the read marks and
both verdicts work as on a tweet gleaning.

Turns follow the tweet Glean's rule (ca_feed.ca_turn): the reply under the
prompt is a read; "Glean news" pressed again inside the thread
(NEWS_FURTHER_MARKER) or a reply asked directly under a news reply is a
read again, which lists the articles the thread's earlier news gleans did
not list (gleaned_news_ids); anything else is a chat about the picks,
which does not list the articles again. Articles the user has already
been shown as picks are never listed (seen_news_ids). What a reply was
shown is pinned in NewsRender, FeedRender's twin, so nothing of the tweet
records changes.

Every node of a news glean is 'chat' (the articles are third-party text,
which never reaches training: the task forces the chat keys on every turn
of a news thread). Nothing at all while NEWS_GLEAN_V1 is off; with it on,
admins, and with NEWS_GLEAN_FOR_ALL every account inside Glean's rollout
gate (source_granted; World risks has its own WORLD_RISKS_FOR_ALL).
"""
import copy
import json
import logging
import re
from datetime import datetime, timedelta

from backend.utils.placeholders import UserExportValidationError
# FeedPick.kind of a news glean's pick (KIND_READ is the tweets').
from backend.utils.reference_log import KIND_NEWS, KIND_WORLD_RISK

log = logging.getLogger(__name__)

NEWS_PROMPT_KEY = "read_news"
# The World risks glean (utils/world_risks.py) runs on this module's
# machinery with its own prompt, placeholder ({world_risks}), list (the
# Sentinel monitor's digest), pick source and pick kind.
WORLD_RISKS_PROMPT_KEY = "read_world_risks"
NEWS_PROMPT_KEYS = (NEWS_PROMPT_KEY, WORLD_RISKS_PROMPT_KEY)
# tool_calls_meta entry of a placeholder "Glean news" created inside a
# news thread: the task reads it as a read again (not "_read", which is
# the tweet Glean's and would make the tweets' turn a read too).
NEWS_FURTHER_MARKER = "_news_read"
WORLD_RISKS_FURTHER_MARKER = "_world_risks_read"
FURTHER_MARKERS = {NEWS_FURTHER_MARKER: "news",
                   WORLD_RISKS_FURTHER_MARKER: "world_risks"}

# {news_items} or {news_items?days=N}; {world_risks}.
NEWS_ITEMS_PATTERN = re.compile(r"\{(?:news_items|world_risks)(\?[^}]*)?\}")


# The pick kinds of this module's two gleans.
NEWS_PICK_KINDS = (KIND_NEWS, KIND_WORLD_RISK)


def source_of(placeholder):
    """"world_risks" for a {world_risks} placeholder, else "news"."""
    return ("world_risks" if (placeholder or "").startswith("{world_risks")
            else "news")
NEWS_ITEMS_KNOWN_KEYS = frozenset({"days"})
NEWS_ITEMS_DEFAULT_DAYS = 1
# Heuristic: at most three days, as {ca_tweets}; the collector keeps two
# weeks, but a longer window only pushes older articles out of the
# budget.
NEWS_ITEMS_MAX_DAYS = 3

# What the model reads in place of {news_items} where the articles are
# not listed again (a chat turn, an older prompt).
NEWS_CHAT_STUB = (
    "(The news articles were listed for the gleaning whose reply follows; "
    "they are not repeated in this turn.)")
NEWS_STUB = "(see the news articles above)"

NEWS_READ_AGAIN_TURN = (
    "Glean the news again: the list above now holds articles that none of "
    "the earlier lists in this conversation had, and none I have already "
    "been shown. Go through them against everything above: your earlier "
    "picks, my marks on them, and whatever I have written since. Your "
    "earlier picks are quoted above by title; they carry no numbers. "
    "Answer in the same shape, a verdict and the picks.")
NEWS_CHAT_TURN_NOTE = (
    "[This turn is a conversation about the news picks above, not another "
    "gleaning: the articles are not in this turn, and the answer is an "
    "ordinary reply to the last message, not a verdict with picks.]")

# Refusals before any model call (the reply's error and REFUSED_MARKER
# code, as the tweet Glean's GLEAN_DAY_DONE).
NEWS_NONE_CODE = "news_glean_empty"
NEWS_NONE_MESSAGE = ("There are no news articles from the last day yet. "
                     "The collector fetches the feeds every 30 minutes.")
NEWS_DONE_CODE = "news_glean_done"
NEWS_DONE_MESSAGE = ("You've gleaned through all of today's news. New "
                     "articles come in every 30 minutes.")
NEWS_DENIED_MESSAGE = "Glean news is not available on your account."

# The model's answer: the tweet feed's fields (ca_feed.FEED_SCHEMA, so
# parse_feed_reply reads it), described for articles.
MAX_NEWS_PICKS = 20


def _news_schema():
    from backend.utils.ca_feed import FEED_SCHEMA
    schema = copy.deepcopy(FEED_SCHEMA)
    props = schema["properties"]
    props["verdict"]["description"] = (
        "One short paragraph: is there anything in today's news worth the "
        "reader's time, and why or why not. Name an article by its title or "
        "its outlet, never by its number: the reader never sees the "
        "numbers.")
    props["picks"]["description"] = (
        f"The articles worth the reader's time, best first, at most "
        f"{MAX_NEWS_PICKS}, one per story. Do not pad: a few or none is a "
        "valid answer.")
    item = props["picks"]["items"]["properties"]
    item["n"]["description"] = ("The article's number in the list, e.g. 12 "
                                "for [#12].")
    item["qt"]["description"] = (
        "One or two sentences in your own voice, addressed to the reader: "
        "why this article matters to them, which intention, open question "
        "or part of their profile it bears on, and what it would change: "
        "what they do, or how they see it. Shown above the article.")
    item["relevance"]["description"] = (
        "0-100: the probability that reading it changes what the reader "
        "does this week or how they see something their profile, their "
        "intentions or the conversation are about.")
    item["recommend"]["description"] = (
        "True only for the articles you would actually tell the reader to "
        "open today.")
    return schema


NEWS_FEED_SCHEMA = _news_schema()


class NewsItemsValidationError(UserExportValidationError):
    """A malformed or refused {news_items} placeholder. Subclasses the
    export error, so every call site that answers a refused {user_export}
    with a 400 and a toast answers this one the same way."""


def check_news_items(text, user, from_news_prompt=False):
    """Refuse {news_items} in *text* (a reply's parent, before any node is
    written) for a user who may not glean news, or with a malformed
    window. *from_news_prompt*: the text is the news prompt "Glean news"
    attached for this user. Raises NewsItemsValidationError. No-op
    without the placeholder, and while NEWS_GLEAN_V1 is off: then
    "{news_items}" is ordinary text (an entry that writes about it), which
    no reply refuses and the task leaves as written."""
    if not text or not news_glean_on():
        return
    for match in NEWS_ITEMS_PATTERN.finditer(text):
        if not source_granted(user, source_of(match.group(0))) or not (
                from_news_prompt or getattr(user, "is_admin", False) is True):
            raise NewsItemsValidationError(NEWS_DENIED_MESSAGE)
        if source_of(match.group(0)) == "news":
            parse_news_days(match.group(0))
        elif match.group(1):
            raise NewsItemsValidationError(
                "{world_risks} takes no parameters.")


# ── Who ────────────────────────────────────────────────────────────────

def _config(config):
    if config is None:
        from flask import current_app
        config = current_app.config
    return config


def news_glean_on(config=None):
    """The NEWS_GLEAN_V1 switch."""
    return bool(_config(config).get("NEWS_GLEAN_V1", False))


# The switch that opens each source to every account inside Glean's
# rollout gate (Peter, 2026-12-16); off, the source is an admin's.
FOR_ALL_SWITCHES = {"news": "NEWS_GLEAN_FOR_ALL",
                    "world_risks": "WORLD_RISKS_FOR_ALL"}


def source_granted(user, source, config=None):
    """Whether Loore's settings give *user* the glean *source* ("news" or
    "world_risks"), whatever the user's own switches: NEWS_GLEAN_V1 is on
    and the user is an admin, or the source's switch (FOR_ALL_SWITCHES) is
    on and the user is inside Glean's rollout gate (glean.glean_allowed:
    GLEAN_FOR_ALL or GLEAN_USER_IDS). World risks also needs a Sentinel
    sign-in to be offered (world_risks.available)."""
    config = _config(config)
    if user is None or not news_glean_on(config):
        return False
    if getattr(user, "is_admin", False) is True:
        return True
    if not config.get(FOR_ALL_SWITCHES.get(source), False):
        return False
    from backend.utils.glean import glean_allowed
    return bool(glean_allowed(user))


def for_all_offers_a_source(config=None):
    """Whether NEWS_GLEAN_FOR_ALL or WORLD_RISKS_FOR_ALL offers a source
    besides People to every account inside the rollout gate (World risks
    only while a Sentinel sign-in is stored): then Glean is on by default
    for an account without X or Community Archive data too
    (glean.glean_default_on). No query unless only World risks is open."""
    config = _config(config)
    if not news_glean_on(config):
        return False
    if config.get("NEWS_GLEAN_FOR_ALL", False):
        return True
    if config.get("WORLD_RISKS_FOR_ALL", False):
        from backend.utils.sentinel import login_state
        return login_state(config) is not None
    return False


def news_glean_available(user, config=None):
    """Whether *user* may glean news (source_granted for "news"): the
    switch is on and the user is an admin, or NEWS_GLEAN_FOR_ALL is on
    and the user is inside Glean's rollout gate. Their own Glean switch
    and News tick are checked on top (glean_sources.enabled)."""
    return source_granted(user, "news", config)


def is_news_prompt_node(node, user):
    """The 'read_news' prompt as "Glean news" attaches it for *user*: their
    own node, linked to their own read_news prompt that Loore wrote (the
    file default). Fails closed."""
    user_id = getattr(user, "id", None)
    if node is None or user_id is None:
        return False
    if (node.human_owner_id or node.user_id) != user_id:
        return False
    if node.get_prompt_key() not in NEWS_PROMPT_KEYS:
        return False
    prompt = node.get_artifact("prompt")
    return (prompt is not None and prompt.user_id == user_id
            and prompt.prompt_key in NEWS_PROMPT_KEYS
            and prompt.generated_by == "default")


def news_turn_allowed(user, news_node, source="news"):
    """Whether the completion task may list *source* ("news" or
    "world_risks") for *user*, whose placeholder sits on *news_node*: the
    source is granted to the user (source_granted); an admin's own
    experiments (a placeholder typed into an entry) included, as for
    {ca_tweets}. Anyone else only from their own prompt as the glean
    attached it, and only while their Glean switch is on and the source
    is among their Glean sources (glean_sources.enabled), as the routes
    check them: a reply asked for under an earlier gleaning reaches the
    list this way too."""
    if not source_granted(user, source):
        return False
    if getattr(user, "is_admin", False) is True:
        return True
    if not is_news_prompt_node(news_node, user):
        return False
    from backend.utils import glean_sources
    return source in glean_sources.enabled(user)


def own_news_prompt_above(node, user, key=NEWS_PROMPT_KEY):
    """Whether *node* or an alive ancestor is a news prompt (*key*: the
    World risks one with WORLD_RISKS_PROMPT_KEY) of *user*'s own: then
    the glean gleans again in that thread."""
    user_id = getattr(user, "id", None)
    seen = set()
    current = node
    while user_id is not None and current is not None \
            and current.id not in seen:
        seen.add(current.id)
        if (current.deleted_at is None
                and (current.human_owner_id or current.user_id) == user_id
                and current.get_prompt_key() == key):
            return True
        current = current.parent
    return False


# ── The placeholder ────────────────────────────────────────────────────

def parse_news_days(placeholder):
    """`days` of a {news_items...} placeholder: 1 by default, at most
    NEWS_ITEMS_MAX_DAYS. Raises NewsItemsValidationError for an unknown
    key or a bad value (never a silent default)."""
    from backend.utils.placeholders import parse_placeholder_params
    params = parse_placeholder_params(placeholder or "")
    unknown = set(params) - NEWS_ITEMS_KNOWN_KEYS
    if unknown:
        raise NewsItemsValidationError(
            f"{{news_items}} has unrecognized param key(s) {sorted(unknown)}.")
    raw = params.get("days")
    if raw is None:
        return NEWS_ITEMS_DEFAULT_DAYS
    try:
        days = int(raw)
    except (TypeError, ValueError):
        days = 0
    if days < 1 or days > NEWS_ITEMS_MAX_DAYS:
        raise NewsItemsValidationError(
            f"{{news_items}} needs days=<whole number 1..{NEWS_ITEMS_MAX_DAYS}>.")
    return days


def find_news_node(node_chain, alive, source=None):
    """(the newest alive node of *node_chain* carrying {news_items} or
    {world_risks}, its placeholder), or (None, None); with *source* only
    that source's placeholder. *alive*: the task's test for a node whose
    text it may read."""
    found, match = None, None
    for node in node_chain:
        if not alive(node):
            continue
        for m in NEWS_ITEMS_PATTERN.finditer(node.get_content() or ""):
            if source is None or source_of(m.group(0)) == source:
                found, match = node, m.group(0)
    return found, match


def requested_source(node):
    """The source a glean pressed inside its own thread asked for again
    (NEWS_FURTHER_MARKER or WORLD_RISKS_FURTHER_MARKER on the
    placeholder), or None. Entry names only, nothing decrypted."""
    from backend.utils.tool_record import entry_names
    names = entry_names(node)
    for marker, source in FURTHER_MARKERS.items():
        if marker in names:
            return source
    return None


def news_requested(node):
    """Whether a news or World risks glean created this placeholder inside
    its own thread (a further marker)."""
    return requested_source(node) is not None


# ── The thread's news replies ──────────────────────────────────────────

def news_reply_ids(node_chain):
    """Ids of the news glean replies in *node_chain*: those with a pinned
    NewsRender (every news reply pins one before its call, so a reply
    with news picks has one too). One query for the whole chain, none
    without an AI reply in it."""
    from backend.extensions import db
    from backend.models import NewsRender
    llm_ids = [n.id for n in node_chain
               if n.node_type == "llm" or n.llm_model]
    if not llm_ids:
        return frozenset()
    return frozenset(r[0] for r in db.session.query(NewsRender.node_id)
                     .filter(NewsRender.node_id.in_(llm_ids)).all())


def is_news_reply(node):
    """A reply that answered a news glean: a pinned render or news picks."""
    if node is None or not (node.node_type == "llm" or node.llm_model):
        return False
    if getattr(node, "news_render", None) is not None:
        return True
    return any(p.kind in NEWS_PICK_KINDS
               for p in (getattr(node, "feed_picks", None) or []))


def is_news_node(node):
    """A node of a news glean (the prompt or a reply): never 'train', as
    the tweet Glean's nodes (ca_feed.is_feed_node)."""
    if node is None:
        return False
    key = node.get_prompt_key() if hasattr(node, "get_prompt_key") else None
    return key in NEWS_PROMPT_KEYS or is_news_reply(node)


def seen_news_ids(user_id, kind=None):
    """External ids (canonical-URL hashes) of the articles *user_id* has
    already been shown as a news glean's pick (*kind*: the World risks
    glean's with KIND_WORLD_RISK), whatever row carries the pick now (a
    saved clip of it included). Left out of every list."""
    from backend.extensions import db
    from backend.models import ExternalItem, FeedPick
    rows = (db.session.query(ExternalItem.external_id)
            .join(FeedPick, FeedPick.external_item_id == ExternalItem.id)
            .filter(FeedPick.user_id == user_id,
                    FeedPick.kind == (kind or KIND_NEWS),
                    ExternalItem.user_id == user_id)
            .distinct().all())
    return {r[0] for r in rows if r[0]}


def gleaned_news_ids(node_chain, reply_ids, user_id):
    """External ids of the articles the earlier news gleans of *user_id*
    in this thread listed (their NewsRender rows): the next one leaves
    them out and reads on. A reply that was deleted or did not complete,
    or another user's, does not count."""
    from backend.models import NewsRender
    candidates = [n.id for n in node_chain
                  if n.id in reply_ids and n.deleted_at is None
                  and n.llm_task_status == "completed"
                  and (n.human_owner_id or n.user_id) == user_id]
    if not candidates:
        return frozenset()
    ids = set()
    for row in NewsRender.query.filter(
            NewsRender.node_id.in_(candidates)).all():
        # A two-step glean read its whole first-step list, the shortlist
        # included.
        for listed in (row.external_ids, row.listed_external_ids):
            ids.update(i for i in (listed or "").split(",") if i)
    return frozenset(ids)


# ── The list ───────────────────────────────────────────────────────────

def _stamp(dt):
    return dt.strftime("%Y-%m-%d %H:%M UTC") if dt else "unknown time"


# How the second step's list marks what it holds of each article.
TEXT_LABEL = "Article text:"
DESCRIPTION_ONLY_LABEL = ("Description only (the article's text could not "
                          "be read):")
SENTINEL_SUMMARY_LABEL = "Summary by Sentinel:"


def format_entry(n, ref):
    """One article as the list shows it: the number, the outlet, when, the
    title; the feed's summary on the next line. In the second step of a
    two-step glean (a ref with "text_mode"), the article's text when it
    was read, else the description, each marked as which it is."""
    head = f"[#{n}] {ref['feed_title']} · {_stamp(ref['published_at'])} — {ref['title']}"
    summary = (ref.get("summary") or "").strip()
    if ref.get("via") == "sentinel":
        return (f"{head}\n{SENTINEL_SUMMARY_LABEL} {summary}" if summary
                else head)
    if ref.get("text_mode") == "text":
        return f"{head}\n{TEXT_LABEL}\n{ref['text']}"
    if ref.get("text_mode") == "description":
        return (f"{head}\n{DESCRIPTION_ONLY_LABEL}\n"
                f"{summary or '(no description)'}")
    return f"{head}\n{summary}" if summary else head


def format_list(refs, stats):
    """The whole list: a header, then the articles in number order (newest
    first)."""
    days = int(stats.get("days") or 1)
    window = "last day" if days == 1 else f"last {days} days"
    shortlisted = (f", shortlisted from {stats['list_count']}"
                   if stats.get("list_count") else "")
    if stats.get("source") == "world_risks":
        header = (f"# World developments, Sentinel's digest of "
                  f"{stats.get('digest_date') or 'the latest day'}"
                  f"{shortlisted}: {len(refs)} items")
        parts = [header] + [format_entry(n, refs[n]) for n in sorted(refs)]
        return "\n\n".join(parts) + "\n"
    header = (f"# News, {window}{shortlisted}: {len(refs)} articles from "
              f"{stats.get('feeds', 0)} feeds"
              + (f", {_stamp(stats.get('window_start'))} to "
                 f"{_stamp(stats.get('window_end'))}" if refs else ""))
    parts = [header]
    for n in sorted(refs):
        parts.append(format_entry(n, refs[n]))
    return "\n\n".join(parts) + "\n"


def _stats_for(refs, days, excluded, skipped):
    dates = [r["published_at"] for r in refs.values() if r["published_at"]]
    return {
        "days": int(days),
        "articles": len(refs),
        "feeds": len({r["feed_key"] for r in refs.values()}),
        "window_start": min(dates) if dates else None,
        "window_end": max(dates) if dates else None,
        "excluded": int(excluded),
        "skipped": int(skipped),
    }


def render_recent_news(days=NEWS_ITEMS_DEFAULT_DAYS, now=None,
                       exclude_external_ids=(), skip_external_ids=()):
    """The articles published in the last *days* (newest first, numbered
    from 1), less *exclude_external_ids* (the user's seen picks, counted
    in stats['excluded']) and *skip_external_ids* (listed by the thread's
    earlier news gleans). Returns (text, stats, refs), refs being {n:
    {item_id, external_id, feed_key, feed_title, title, url, summary,
    published_at}}. One query."""
    from backend.extensions import db
    from backend.models import NewsItem
    now = now or datetime.utcnow()
    since = now - timedelta(days=int(days))
    rows = (NewsItem.query
            .filter(NewsItem.published_at >= since,
                    # Old news republished (news_text) is never listed.
                    db.or_(NewsItem.old_news.is_(None),
                           NewsItem.old_news.is_(False)))
            .order_by(NewsItem.published_at.desc(), NewsItem.id.desc())
            .all())
    exclude = set(exclude_external_ids or ())
    skip = set(skip_external_ids or ())
    refs, excluded, skipped = {}, 0, 0
    for row in rows:
        if row.external_id in exclude:
            excluded += 1
            continue
        if row.external_id in skip:
            skipped += 1
            continue
        refs[len(refs) + 1] = {
            "item_id": row.id, "external_id": row.external_id,
            "feed_key": row.feed_key, "feed_title": row.feed_title,
            "title": row.title, "url": row.url, "summary": row.summary,
            "published_at": row.published_at,
        }
    stats = _stats_for(refs, days, excluded, skipped)
    return format_list(refs, stats), stats, refs


def newest_news_that_fit(text, stats, refs, room, count):
    """The newest articles of a render whose list fits *room* tokens as
    *count* (text -> tokens) counts it: the render itself when it fits
    whole, else a render of the first (newest) articles that fit, or None
    when not even one does. The articles are numbered newest first, so
    the cut keeps numbers 1..k and the next news glean reads on from
    k+1's article. Same contract as community_archive.newest_that_fit."""
    if room is None or room <= 0:
        return None
    if count(text) <= room:
        return text, stats, refs
    if not refs:
        return None
    header = count(format_list({}, dict(stats, feeds=10 ** 4))) + 40
    used, chosen = header, []
    for n in sorted(refs):
        cost = count(format_entry(n, refs[n])) + 2
        if used + cost > room:
            break
        used += cost
        chosen.append(n)
    while chosen:
        kept = {n: refs[n] for n in chosen}
        kept_stats = dict(stats)
        kept_stats.update(_stats_for(kept, stats.get("days") or 1,
                                     stats.get("excluded") or 0,
                                     stats.get("skipped") or 0),
                          window_articles=len(refs))
        rendered = format_list(kept, kept_stats)
        if count(rendered) <= room:
            return rendered, kept_stats, kept
        chosen = chosen[:max(0, len(chosen) - max(1, len(chosen) // 20))]
    return None


def record_news_render(node, stats, refs, days=1, steps=1,
                       listed_external_ids=None, step1=None, scores=None,
                       source=None):
    """Pin what this reply's list held (NewsRender). Adds to the session or
    updates the reply's row; the caller's next commit lands it, before
    the call. *listed_external_ids*: what the first step judged and did
    not keep (the next glean in the thread leaves those out, with the
    list sent); *scores*: {NewsItem id: score} of a scoring first step."""
    from sqlalchemy.exc import IntegrityError
    from backend.extensions import db
    from backend.models import NewsRender
    row = NewsRender.query.filter_by(node_id=node.id).first()
    if row is None:
        try:
            with db.session.begin_nested():
                db.session.add(NewsRender(node_id=node.id))
        except IntegrityError:
            pass
        row = NewsRender.query.filter_by(node_id=node.id).first()
    order = sorted(refs)
    row.source = "world_risks" if source == "world_risks" else None
    row.days = int(days)
    row.window_start = stats.get("window_start")
    row.window_end = stats.get("window_end")
    row.item_count = len(order)
    row.feed_count = int(stats.get("feeds") or 0)
    row.excluded_count = int(stats.get("excluded") or 0)
    row.item_ids = ",".join(str(refs[n]["item_id"]) for n in order)
    row.external_ids = ",".join(refs[n]["external_id"] for n in order)
    row.dropped_picks = 0
    row.steps = int(steps)
    row.list_count = int(stats.get("list_count") or len(order))
    row.listed_external_ids = (",".join(listed_external_ids)
                               if listed_external_ids else None)
    row.shortlist_count = stats.get("shortlist_count")
    row.step1 = step1
    row.cut_count = stats.get("cut_count")
    row.failed_batches = stats.get("failed_batches")
    row.set_scores(scores)
    # Of the list as sent (after any cut to the prompt's budget).
    modes = [refs[n].get("text_mode") for n in order]
    row.text_count = (sum(1 for m in modes if m == "text")
                      if any(modes) else None)
    row.text_missing_count = (sum(1 for m in modes if m == "description")
                              if any(modes) else None)
    row.created_at = datetime.utcnow()
    db.session.add(row)
    return row


def news_window_fields(row):
    """What a news reply read, for its owner's thread page (the window
    line): the day's list, how the first step judged it, and what step 2
    read. None without a render."""
    if row is None:
        return None
    from backend.utils.timefmt import iso_utc
    return {
        "articles": row.list_count or row.item_count,
        "feeds": row.feed_count,
        "steps": row.steps or 1,
        "step1": row.step1,
        "shortlisted": row.shortlist_count,
        "sent": row.item_count,
        "with_text": row.text_count,
        "description_only": row.text_missing_count,
        "cut": row.cut_count,
        "failed_batches": row.failed_batches,
        "window_start": iso_utc(row.window_start),
        "window_end": iso_utc(row.window_end),
    }


# ── The picks ──────────────────────────────────────────────────────────

def find_article_row(user_id, external_id):
    """The user's row for the article: their saved clip of it first, else
    an earlier news pick's row. None when there is none."""
    from backend.models import (
        ExternalItem, NEWS_PICK_SOURCE, WORLD_RISK_PICK_SOURCE)
    from backend.utils.web_clip import SOURCE_WEB_CLIP
    rows = (ExternalItem.query
            .filter(ExternalItem.user_id == user_id,
                    ExternalItem.source.in_((SOURCE_WEB_CLIP,
                                             NEWS_PICK_SOURCE,
                                             WORLD_RISK_PICK_SOURCE)),
                    ExternalItem.external_id == external_id)
            .order_by(ExternalItem.id.asc()).all())
    saved = [r for r in rows if r.is_saved]
    if saved:
        return saved[0]
    return rows[0] if rows else None


def pick_read(ref):
    """(content, pick_meta) of a pick's row: what Loore read of the article
    (owner, 2026-12-03). The text step 2 sent, as cut for its budget, when
    the article's text was read; else the outlet's description, with why
    (the NewsItem's text_status; "one_step" for a glean that reads
    descriptions only). For a World risks item, Sentinel's summary."""
    summary = (ref.get("summary") or "").strip()
    if ref.get("via") == "sentinel":
        meta = {"read": "summary", "via": "sentinel", "chars": len(summary)}
        if ref.get("discussion_url"):
            meta["discussion_url"] = ref["discussion_url"]
        return summary, meta
    if ref.get("text_mode") == "text" and ref.get("text"):
        return ref["text"], {"read": "text", "chars": len(ref["text"])}
    reason = (ref.get("text_status") or "unread") if ref.get("text_mode") \
        else "one_step"
    return summary, {"read": "description", "reason": reason[:32],
                     "chars": len(summary)}


# Why Loore had only the outlet's description, in plain words for the
# card and the reference page (by the NewsItem's text_status).
DESCRIPTION_REASONS = {
    "robots": "this site does not allow programs to read its pages",
    "too_short": "the page had too little text to read",
    "not_html": "the link does not lead to a web page",
    "too_large": "the page is too large to read",
    "timeout": "the page did not answer in time",
    "too_many_redirects": "the page sent the reader on too many redirects",
    "http_401": "the site does not show the page to programs",
    "http_403": "the site does not show the page to programs",
    "http_404": "the page was not found",
    "http_410": "the page was not found",
    "http_429": "the site asked programs to come back later",
    "one_step": "this glean reads the outlets' descriptions only",
}


def description_reason(code):
    """The plain words for *code* (see DESCRIPTION_REASONS)."""
    if code in DESCRIPTION_REASONS:
        return DESCRIPTION_REASONS[code]
    if (code or "").startswith("http_"):
        return "the site answered with an error"
    return "the page could not be read"


def loore_read_fields(item):
    """What Loore read of a glean's pick, for its owner's card and
    reference page: {"mode": "text" | "description" | "summary", "chars",
    "reason" (plain words, for a description), "via" ("Sentinel"),
    "discussion_url", "site" (Sentinel's)}. None for any other row."""
    raw = getattr(item, "pick_meta", None)
    if not raw:
        return None
    try:
        meta = json.loads(raw)
    except (TypeError, ValueError):
        return None
    mode = meta.get("read") if isinstance(meta, dict) else None
    if mode not in ("text", "description", "summary"):
        return None
    via = "Sentinel" if meta.get("via") == "sentinel" else None
    where = None
    if via:
        try:
            from backend.utils.sentinel import site
            where = site()
        except Exception:  # noqa: BLE001 - the link is optional
            where = None
    try:
        chars = int(meta.get("chars") or 0)
    except (TypeError, ValueError):
        chars = 0
    return {
        "mode": mode,
        "chars": chars,
        "reason": (description_reason(meta.get("reason"))
                   if mode == "description" else None),
        "via": via,
        "discussion_url": meta.get("discussion_url") or None,
        "site": where,
    }


def save_news_picks(user_id, node, picks, picked_by=None, kind=KIND_NEWS):
    """Persist one reply's picks: an ExternalItem per article (the user's
    own row for it, else a new pick row, NEWS_PICK_SOURCE or for *kind*
    KIND_WORLD_RISK WORLD_RISK_PICK_SOURCE: not a saved reference) and a
    FeedPick of *kind* per article. The pick row holds what Loore read
    (pick_read), also an earlier pick's row the user has not saved,
    edited or had read aloud. Idempotent per reply. Refused
    (ReadBeforeDeletion) when the user's "Delete all my content" came
    after the glean was asked for. Adds to the session; the caller
    commits. Returns the FeedPick rows in rank order."""
    from backend.extensions import db
    from backend.models import (
        ExternalItem, FeedPick, NEWS_PICK_SOURCE, PICK_SOURCES,
        WORLD_RISK_PICK_SOURCE)
    from backend.utils.hidden_rows import (
        ReadBeforeDeletion, read_before_deletion,
    )
    from backend.utils.reference_log import stamp_prior
    if read_before_deletion(user_id, getattr(node, "created_at", None)):
        raise ReadBeforeDeletion(f"user {user_id}: content deleted since "
                                 "the news glean was asked for")
    existing = (FeedPick.query.filter_by(node_id=node.id, kind=kind)
                .order_by(FeedPick.rank.asc()).all())
    if existing:
        return existing
    render = getattr(node, "news_render", None)
    decided_at = ((render.created_at if render is not None else None)
                  or node.created_at or datetime.utcnow())
    rows = []
    pick_source = (WORLD_RISK_PICK_SOURCE if kind == KIND_WORLD_RISK
                   else NEWS_PICK_SOURCE)
    for pick in picks:
        ref = pick["ref"]
        content, meta = pick_read(ref)
        item = find_article_row(user_id, ref["external_id"])
        if item is None:
            item = ExternalItem(
                user_id=user_id, source=pick_source,
                external_id=ref["external_id"], title=ref["title"][:512],
                author_name=(ref.get("feed_title") or "")[:128] or None,
                url=(ref.get("url") or ref.get("discussion_url")
                     or "")[:512] or None,
                posted_at=ref.get("published_at"),
                # What a public feed (or Sentinel's digest) published.
                public_source=True,
            )
            item.set_content(content)
            item.pick_meta = json.dumps(meta, sort_keys=True)
            db.session.add(item)
            db.session.flush()
        elif (item.source in PICK_SOURCES and item.edited_at is None
              and not item.audio_tts_url):
            # An earlier glean's pick of it, not saved: it holds what
            # Loore read this time.
            item.set_content(content)
            item.pick_meta = json.dumps(meta, sort_keys=True)
        row = FeedPick(
            user_id=user_id, node_id=node.id, external_item_id=item.id,
            kind=kind, rank=pick["rank"], relevance=pick["relevance"],
            recommended=pick["recommend"],
            picked_by=picked_by or getattr(node, "llm_model", None),
        )
        row.set_why(pick["qt"])
        stamp_prior(row, item, decided_at)
        db.session.add(row)
        rows.append(row)
    return rows


def count_dropped(reply_text, refs):
    """How many cited numbers had no article in the list (each once)."""
    from backend.utils.ca_feed import pick_numbers
    return len(set(pick_numbers(reply_text)) - set(refs))


def collect_news_reply(node, resp, refs, kind=KIND_NEWS):
    """The model's JSON answer → the reply's picks and its text: the
    verdict, then each pick's note over the {quote_ext:ID} marker of its
    article (ca_feed.render_feed_reply). Raises ca_feed.FeedReplyError for
    a refusal, a cut-off answer or one that is not the promised object."""
    from backend.utils.ca_feed import (
        FeedReplyError, parse_feed_reply, render_feed_reply)
    if resp.get("refused"):
        model_name = node.llm_model or "unknown model"
        err = FeedReplyError(f"the model refused the news glean ({model_name})")
        err.user_text = (f"The model ({model_name}) refused this news glean. "
                         "Choose another model.")
        raise err
    if resp.get("truncated"):
        raise FeedReplyError(
            "news reply was cut off at the output limit (max_tokens)")
    render = getattr(node, "news_render", None)
    if render is not None:
        render.dropped_picks = count_dropped(resp["content"], refs)
    verdict, picks = parse_feed_reply(resp["content"], refs)
    rows = save_news_picks(node.human_owner_id, node,
                           picks[:MAX_NEWS_PICKS], kind=kind)
    empty = ("Nothing in today's digest would change what you do next."
             if kind == KIND_WORLD_RISK
             else "Nothing in today's news would change what you do next.")
    resp["content"] = render_feed_reply(
        verdict or empty,
        [(r.get_why(), r.external_item_id) for r in rows])
    log.info("Node %s: news reply with %d picks (%d recommended)",
             node.id, len(rows), sum(1 for r in rows if r.recommended))
    return resp


# ── Later turns ────────────────────────────────────────────────────────

def news_pick_label(title, outlet):
    """How the marks note names an earlier news pick: its title and
    outlet, never a number."""
    from backend.utils.ca_feed import _excerpt
    who = f" ({outlet})" if outlet else ""
    return f'the article "{_excerpt(title)}"{who}'


def render_news_reply_for_model(text, user_id):
    """An earlier news reply as the model reads it on a later turn: each
    pick's {quote_ext:ID} marker becomes the article, by its outlet, date,
    title and summary, with no number of any kind (as
    ca_feed.render_read_reply_for_model does for tweets). Owner-only.
    Returns (text, resolved_item_ids, labels)."""
    from backend.utils.quotes import (
        EXT_QUOTE_PLACEHOLDER_PATTERN, find_ext_quote_ids, get_ext_quote_data)
    if not text:
        return text, [], {}
    item_ids = find_ext_quote_ids(text)
    if not item_ids:
        return text, [], {}
    data = get_ext_quote_data(item_ids, user_id)
    resolved, labels = [], {}

    def replace(match):
        item_id = int(match.group(1))
        d = data.get(item_id)
        if d is None:
            return "[An article picked here earlier is no longer available.]"
        resolved.append(item_id)
        outlet = d.get("author_name") or ""
        title = d.get("title") or ""
        labels[item_id] = news_pick_label(title, outlet)
        attrs = f' outlet="{_attr(outlet)}"' if outlet else ""
        if d.get("posted_at"):
            attrs += f' published="{d["posted_at"][:10]}"'
        return (f'<picked_article{attrs} title="{_attr(title)}">\n'
                f'{d.get("content") or ""}\n</picked_article>')

    text = re.sub(EXT_QUOTE_PLACEHOLDER_PATTERN, replace, text)
    return text, resolved, labels


def _attr(value):
    return json.dumps(value or "")[1:-1]


# ── Two steps (NEWS_GLEAN_STEPS = 2) ───────────────────────────────────
#
# One press of "Glean news" makes two calls on the same model (the reply's,
# by Glean's rule), each logged as a cost row:
#   1. broad: the day's list (titles and descriptions) under the
#      'read_news_shortlist' instructions; the answer is numbers only
#      (NEWS_SHORTLIST_SCHEMA), at most NEWS_SHORTLIST_MAX;
#   2. strict: the read_news prompt over the shortlist, each article with
#      up to NEWS_TEXT_CHARS of its own text when it could be read
#      (utils/news_text.ensure_texts), else its description, each marked;
#      NEWS_STEP_TWO_NOTE closes the prompt.
# A first step that keeps nothing ends the glean with NOTHING_TODAY and no
# second call.

NEWS_SHORTLIST_KEY = "read_news_shortlist"
# The most articles the first step may keep (owner, 2026-12-03).
NEWS_SHORTLIST_MAX = 150

NEWS_SHORTLIST_SCHEMA = {
    "type": "object",
    "properties": {
        "keep": {
            "type": "array",
            "description": (
                f"The numbers of the articles to keep for a closer reading, "
                f"at most {NEWS_SHORTLIST_MAX}: every article that has a "
                "chance of bearing on the reader's profile, intentions or "
                "conversation; when in doubt, keep it. One per story."),
            "items": {"type": "integer"},
        },
    },
    "required": ["keep"],
    "additionalProperties": False,
}

NEWS_SHORTLIST_NOTE = (
    "[This is the first, broad step of the gleaning: answer only with the "
    "numbers of the articles to keep for a closer reading, as the "
    "instructions above say. No verdict and no reasons in this step; the "
    "next step reads the shortlisted articles' own text.]")

NEWS_STEP_TWO_NOTE = (
    "[The list above is a shortlist of today's news, kept from the day's "
    "articles in a first, broad pass. Each article in it carries either "
    "the start of its own text (marked \"Article text\") or only the "
    "outlet's description (marked \"Description only\"). Base each reason "
    "on what the article's text says, not on what its title suggests; "
    "when an article has only its description, say so plainly in its "
    "reason. Leave out an article that reports nothing new: old news, or a "
    "repeat of what is already known. Answer with a verdict and the picks, "
    "as the instructions above say.]")

NOTHING_TODAY = ("Nothing in today's news looks like it bears on your "
                 "profile, your intentions or this conversation.")


def news_glean_steps(config=None):
    """NEWS_GLEAN_STEPS: 1 or 2 (anything else reads as 2)."""
    if config is None:
        from flask import current_app
        config = current_app.config
    return 1 if config.get("NEWS_GLEAN_STEPS", 2) in (1, "1") else 2


def shortlist_instructions(user_id):
    """The first step's instructions: the user's read_news_shortlist
    prompt (Loore's default unless an admin saved their own), without its
    profile, intentions and list sections, which the first step shares
    with the second."""
    from backend.utils.prompts import get_user_prompt
    text = get_user_prompt(user_id, NEWS_SHORTLIST_KEY) or ""
    return text.split("## Profile", 1)[0].strip()


def shortlist_messages(messages, news_prompt_text, instructions):
    """The first step's messages: the assembled prompt with the read_news
    instructions (the prompt's text before its "## Profile" section)
    replaced by the shortlist *instructions*, and NEWS_SHORTLIST_NOTE
    closing it. A read_news prompt edited past recognition keeps its text,
    and the instructions go into the closing note instead."""
    msgs = copy.deepcopy(messages)
    old = (news_prompt_text or "").split("## Profile", 1)[0].strip()
    swapped = False
    if old:
        for message in msgs:
            for block in (message.get("content") or []):
                if (isinstance(block, dict) and block.get("type") == "text"
                        and old in (block.get("text") or "")):
                    block["text"] = block["text"].replace(old, instructions, 1)
                    swapped = True
                    break
            if swapped:
                break
    note = NEWS_SHORTLIST_NOTE if swapped else (
        f"{NEWS_SHORTLIST_NOTE}\n\n{instructions}")
    msgs.append({"role": "user", "content": [{"type": "text", "text": note}]})
    return msgs


def parse_shortlist(resp, refs):
    """The numbers the first step kept, in list order, each once, only
    numbers of the list, at most NEWS_SHORTLIST_MAX. Raises
    ca_feed.FeedReplyError for a refusal, a cut-off answer or one that is
    not the promised object."""
    from backend.utils.ca_feed import FeedReplyError
    if resp.get("refused"):
        err = FeedReplyError("the model refused the news shortlist")
        err.user_text = "The model refused this news glean. Choose another model."
        raise err
    if resp.get("truncated"):
        raise FeedReplyError("news shortlist was cut off at the output limit")
    try:
        data = json.loads(resp.get("content") or "")
    except (TypeError, ValueError) as e:
        raise FeedReplyError(f"news shortlist is not JSON: {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("keep"), list):
        raise FeedReplyError("news shortlist lacks a keep list")
    kept = set()
    for raw in data["keep"]:
        try:
            n = int(raw)
        except (TypeError, ValueError):
            continue
        if n in refs:
            kept.add(n)
    return sorted(kept)[:NEWS_SHORTLIST_MAX]


def nothing_today(resp, cost_logged=False, verdict=None):
    """A first step that kept nothing ends the glean: its own response
    (billed, so its cost is logged by the finalize) carrying the reply the
    collect renders, the verdict alone. *cost_logged*: every call's cost
    row is written already (the scoring calls write their own), so the
    response carries no usage, and is marked like a reply whose usage is
    not logged by the finalize (cut_off)."""
    out = dict(resp)
    out["content"] = json.dumps({"verdict": verdict or NOTHING_TODAY,
                                 "picks": []})
    if cost_logged:
        for key in list(out):
            if key.endswith("tokens"):
                out[key] = 0
        out["cut_off"] = True
    return out


def second_step_list(refs, kept, stats, now=None, fetch_texts=None,
                     scores=None, read_pages=True):
    """The second step's list: the kept articles of the first step's
    *refs*, in the same order, renumbered from 1, each with its text when
    it was read (fetched now for those that need it, utils/news_text) or
    its description, and its first-step score (*scores*, {n: score}). An
    article its page shows to be old news (NewsItem.old_news) is left
    out. The text is model input only: nothing here writes it to a user's
    row. Commits what was read to the shared rows. Returns (text, stats,
    refs)."""
    from backend.extensions import db
    from backend.models import NewsItem
    from backend.utils import news_text
    if not read_pages:
        # The World risks glean: no pages are read; Sentinel's summary is
        # the item's text (utils/world_risks).
        refs2 = {}
        for n in kept:
            ref = dict(refs[n])
            if scores is not None:
                ref["score"] = scores.get(n, 0)
            refs2[len(refs2) + 1] = ref
        stats2 = dict(stats)
        stats2.update(_stats_for(refs2, stats.get("days") or 1,
                                 stats.get("excluded") or 0,
                                 stats.get("skipped") or 0))
        stats2.update(list_count=len(refs), shortlist_count=len(refs2),
                      old_news=0, text_count=None, text_missing_count=None)
        return format_list(refs2, stats2), stats2, refs2
    ids = [refs[n]["item_id"] for n in kept]
    rows = {r.id: r for r in NewsItem.query.filter(NewsItem.id.in_(ids)).all()}
    (fetch_texts or news_text.ensure_texts)(
        [rows[i] for i in ids if i in rows], now=now)
    db.session.commit()
    refs2, old = {}, 0
    for n in kept:
        ref = dict(refs[n])
        row = rows.get(ref["item_id"])
        if row is not None and row.old_news:
            old += 1
            continue
        if scores is not None:
            ref["score"] = scores.get(n, 0)
        text = row.text if row is not None and row.text_status in (
            news_text.HAVE_TEXT) else None
        if row is not None:
            ref["published_at"] = row.published_at
            ref["text_status"] = row.text_status
        if text:
            ref["text"] = text[:news_text.NEWS_TEXT_CHARS]
            ref["text_mode"] = "text"
        else:
            ref["text_mode"] = "description"
        refs2[len(refs2) + 1] = ref
    stats2 = dict(stats)  # what step 1 recorded (failed batches) stays
    stats2.update(_stats_for(refs2, stats.get("days") or 1,
                             stats.get("excluded") or 0,
                             stats.get("skipped") or 0))
    stats2.update(
        list_count=len(refs), shortlist_count=len(refs2), old_news=old,
        text_count=sum(1 for r in refs2.values() if r["text_mode"] == "text"),
        text_missing_count=sum(1 for r in refs2.values()
                               if r["text_mode"] == "description"))
    return format_list(refs2, stats2), stats2, refs2


def replace_list(messages, old_text, new_text, note=None):
    """Put *new_text* (the second step's list) in place of *old_text* (the
    first step's) in the assembled prompt, and close it with
    NEWS_STEP_TWO_NOTE. Returns whether the list was found."""
    old = (old_text or "").rstrip()
    for message in messages:
        for block in (message.get("content") or []):
            if (isinstance(block, dict) and block.get("type") == "text"
                    and old and old in (block.get("text") or "")):
                block["text"] = block["text"].replace(old, new_text.rstrip(), 1)
                messages.append({"role": "user", "content": [
                    {"type": "text", "text": note or NEWS_STEP_TWO_NOTE}]})
                return True
    return False


# ── Step 2's budget ────────────────────────────────────────────────────

# A text shrinks to fit the budget down to this many characters before any
# shortlisted article is left out of step 2.
NEWS_TEXT_FLOOR_CHARS = 1500


def _with_text_cap(refs, cap):
    out = {}
    for n, ref in refs.items():
        if ref.get("text_mode") == "text" and len(ref.get("text") or "") > cap:
            ref = dict(ref, text=_cut_text(ref["text"], cap))
        out[n] = ref
    return out


def _cut_text(text, cap):
    head = text[:cap]
    if " " in head[-200:]:
        head = head.rsplit(" ", 1)[0]
    return head + "…"


def _renumbered(refs, keep):
    return {i: refs[n] for i, n in enumerate(sorted(keep), start=1)}


def fit_step_two(text, stats, refs, room, count):
    """Step 2's list within *room* tokens (as *count* counts): the whole
    shortlist whenever it can fit, each article's text cut evenly (to the
    same length, at least NEWS_TEXT_FLOOR_CHARS); only below that floor
    are articles left out, the lowest-scored first (equal scores: the
    older first; without scores, the oldest). Left-out articles are
    counted (stats["cut_count"], their external ids in stats["cut_ids"])
    and stay listable for the next glean. Same contract as
    newest_news_that_fit."""
    if room is None or room <= 0:
        return None
    if count(text) <= room:
        return text, dict(stats, cut_count=0, cut_ids=[]), refs
    from backend.utils.news_text import NEWS_TEXT_CHARS

    def render(subset, cap):
        capped = _with_text_cap(subset, cap)
        sub_stats = dict(stats)
        sub_stats.update(_stats_for(capped, stats.get("days") or 1,
                                    stats.get("excluded") or 0,
                                    stats.get("skipped") or 0))
        return format_list(capped, sub_stats), sub_stats, capped

    # The cap that fits, by halving the gap between the floor and the
    # longest text (a few counts).
    longest = max((len(r.get("text") or "") for r in refs.values()),
                  default=0)
    lo, hi = NEWS_TEXT_FLOOR_CHARS, max(NEWS_TEXT_FLOOR_CHARS,
                                        min(longest, NEWS_TEXT_CHARS))
    fitted = render(refs, lo)
    if count(fitted[0]) <= room:
        while hi - lo > 250:
            mid = (lo + hi) // 2
            trial = render(refs, mid)
            if count(trial[0]) <= room:
                lo, fitted = mid, trial
            else:
                hi = mid
        out_text, out_stats, out_refs = fitted
        out_stats.update(cut_count=0, cut_ids=[], text_cap=lo)
        return out_text, out_stats, out_refs
    # At the floor it is still too long: leave out the lowest-scored
    # (equal scores: the older first). Each article's cost at the floor is
    # counted once; the best that fit are kept, then the list is counted
    # as rendered and trimmed further if the estimate was short.
    floor_refs = _with_text_cap(refs, NEWS_TEXT_FLOOR_CHARS)
    cost = {n: count(format_entry(n, floor_refs[n])) + 2 for n in refs}
    header = count(format_list({}, dict(stats, feeds=10 ** 4))) + 40
    best_first = sorted(refs, key=lambda n: (refs[n].get("score", 0),
                                             refs[n].get("published_at")
                                             or datetime.min), reverse=True)
    keep, used = [], header
    for n in best_first:
        if used + cost[n] <= room:
            keep.append(n)
            used += cost[n]
    while keep:
        out_text, out_stats, out_refs = render(_renumbered(refs, keep),
                                               NEWS_TEXT_FLOOR_CHARS)
        if count(out_text) <= room:
            cut = [refs[n]["external_id"] for n in sorted(refs)
                   if n not in set(keep)]
            out_stats.update(cut_count=len(cut), cut_ids=cut,
                             text_cap=NEWS_TEXT_FLOOR_CHARS)
            return out_text, out_stats, out_refs
        keep = keep[:-max(1, len(keep) // 20)]  # the lowest-ranked go
    return None


def shown_by_first_step(refs, kept, unscored=()):
    """External ids of the first step's list that it judged and did not
    keep: the next glean in the thread leaves these out, with the list
    step 2 sent. Articles of a failed scoring batch (*unscored*, list
    numbers) were not judged and stay listable, as do shortlisted
    articles step 2 could not fit."""
    kept, unscored = set(kept), set(unscored)
    return [refs[n]["external_id"] for n in sorted(refs)
            if n not in kept and n not in unscored]


# ── Step 1 by scoring (NEWS_GLEAN_STEP1 = "score") ─────────────────────
#
# The day's list goes out in batches of NEWS_SCORE_BATCH articles. Every
# call is the same prefix (the scoring instructions, the profile, the
# intentions and the conversation, byte for byte the same, so the
# provider's prompt cache serves it after the first call) and its batch
# last. The model gives each article of its batch a score from 1 to 10;
# a number it leaves out scores 0. The first batch goes alone (it writes
# the cache), the rest at most NEWS_SCORE_POOL at a time, all within
# NEWS_SCORE_DEADLINE_SECONDS; a failed batch is tried once more, then its
# articles score 0 and the render says how many batches failed. The
# NEWS_SHORTLIST_MAX best with at least NEWS_SCORE_MIN go to step 2.

NEWS_SCORE_KEY = "read_news_score"
NEWS_SCORE_MIN = 5
NEWS_SCORE_POOL = 8
NEWS_SCORE_DEADLINE_SECONDS = 120
NEWS_SCORE_LIST_STUB = ("(The articles to score are in the last message, "
                        "a batch at a time.)")

NEWS_SCORE_SCHEMA = {
    "type": "object",
    "properties": {
        "scores": {
            "type": "array",
            "description": ("One entry per article of the batch, its "
                            "fields in this order: its number, a short "
                            "reason, then its score from 1 to 10."),
            "items": {
                "type": "object",
                # The reason comes before the score, so the score follows
                # from it (owner, 2026-12-03); dicts keep this order.
                "properties": {
                    "n": {"type": "integer",
                          "description": "The article's number in the batch."},
                    "reason": {"type": "string",
                               "description": (
                                   "At most 12 words: what in the reader's "
                                   "profile, intentions or conversation this "
                                   "article could bear on, or \"nothing\".")},
                    "score": {"type": "integer",
                              "description": (
                                  "1-10: the chance that this article bears "
                                  "on the reader's profile, intentions or "
                                  "conversation (1 no connection, 5 marginal "
                                  "but possible, 8 clearly connected, 10 "
                                  "directly answers something they hold).")},
                },
                "required": ["n", "reason", "score"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["scores"],
    "additionalProperties": False,
}


def news_glean_step1(config=None):
    """NEWS_GLEAN_STEP1: "score" (default) or "shortlist"."""
    if config is None:
        from flask import current_app
        config = current_app.config
    return "shortlist" if config.get("NEWS_GLEAN_STEP1") == "shortlist" \
        else "score"


def news_score_batch(config=None):
    if config is None:
        from flask import current_app
        config = current_app.config
    try:
        return max(1, int(config.get("NEWS_SCORE_BATCH") or 25))
    except (TypeError, ValueError):
        return 25


def score_instructions(user_id, key=NEWS_SCORE_KEY):
    """The scoring instructions: the user's read_news_score prompt (*key*:
    the World risks glean's own), Loore's default unless an admin saved
    their own, without its profile, intentions and list sections."""
    from backend.utils.prompts import get_user_prompt
    text = get_user_prompt(user_id, key) or ""
    return text.split("## Profile", 1)[0].strip()


def score_prefix(messages, news_prompt_text, instructions, list_text):
    """The fixed part of every scoring call: the assembled prompt with the
    read_news instructions replaced by the scoring *instructions* and the
    day's list (*list_text*) by NEWS_SCORE_LIST_STUB. The same bytes for
    every batch. Returns (messages, swapped)."""
    msgs = copy.deepcopy(messages)
    old = (news_prompt_text or "").split("## Profile", 1)[0].strip()
    listed = (list_text or "").rstrip()
    swapped = False
    for message in msgs:
        for block in (message.get("content") or []):
            if not (isinstance(block, dict) and block.get("type") == "text"):
                continue
            body = block.get("text") or ""
            if listed and listed in body:
                body = body.replace(listed, NEWS_SCORE_LIST_STUB, 1)
            if old and old in body and not swapped:
                body = body.replace(old, instructions, 1)
                swapped = True
            block["text"] = body
    return msgs, swapped


def mark_prefix_for_cache(prefix, provider):
    """Mark the end of the scoring prefix for *provider*'s prompt cache, in
    place: Anthropic's cache_control, else OpenAI's explicit breakpoint.
    OpenAI (GPT-5.6 and later) writes the cache only at a breakpoint, by
    default the end of the last user message, which is each call's own
    batch: without one at the prefix's end no call read another's entry
    (round 4: 27 calls, every one writing its whole prompt, none reading).
    The calls then ask for explicit mode (get_completion's
    explicit_cache), so only the prefix is written."""
    from backend.utils.one_shot_cache import CACHE_BREAKPOINT_KEY
    blocks = prefix[-1].get("content") if prefix else None
    if not (isinstance(blocks, list) and blocks
            and isinstance(blocks[-1], dict)):
        return prefix
    if provider == "anthropic":
        blocks[-1]["cache_control"] = {"type": "ephemeral"}
    else:
        blocks[-1][CACHE_BREAKPOINT_KEY] = {"mode": "explicit"}
    return prefix


def score_batch_message(batch_refs, instructions=None):
    """The last message of a scoring call: its batch of articles, numbered
    from 1 (titles and descriptions only), and what to answer."""
    local = {i: ref for i, ref in enumerate(batch_refs, start=1)}
    if any(ref.get("via") == "sentinel" for ref in local.values()):
        listing = "\n\n".join(
            ["# Items to score:"]
            + [format_entry(n, local[n]) for n in sorted(local)]) + "\n"
    else:
        stats = _stats_for(local, 1, 0, 0)
        listing = format_list(local, stats).replace(
            "# News, last day:", "# Articles to score:", 1)
    note = ("Score every article of this batch as the instructions above "
            "say. For each article give, in this order: its number in this "
            "batch, then your reason in at most 12 words (what in my "
            "profile, my intentions or the conversation it could bear on, "
            "or \"nothing\"), then its score from 1 to 10, which follows "
            "from that reason.")
    if instructions:
        note = f"{instructions}\n\n{note}"
    return {"role": "user", "content": [
        {"type": "text", "text": f"{listing}\n{note}"}]}


# A reason longer than this is cut when stored.
NEWS_SCORE_REASON_CHARS = 120
# A scoring call's output cap: NEWS_SCORE_TOKENS_PER_ARTICLE (config, 80)
# for each article of its batch, plus this margin. A reason that runs on
# ends the answer at the cap instead of using the model's whole output
# allowance; the complete entries before the cut are kept.
NEWS_SCORE_TOKENS_MARGIN = 200
# A model that thinks (or reasons) before it answers spends those tokens
# from the same cap; scoring runs at the model's lowest effort
# (SUPPORTED_MODELS "lowest_effort"), and its cap gets this much more
# (NEWS_SCORE_THINKING_TOKENS, config) for the thinking.
NEWS_SCORE_THINKING_DEFAULT = 4000
# A scoring call's per-read timeout: at most this, and never more than the
# time the step has left when the call starts.
NEWS_SCORE_READ_SECONDS = 30


def news_score_tokens_per_article(config=None):
    if config is None:
        from flask import current_app
        config = current_app.config
    try:
        return max(20, int(config.get("NEWS_SCORE_TOKENS_PER_ARTICLE") or 80))
    except (TypeError, ValueError):
        return 80


def news_score_thinking_tokens(config=None):
    if config is None:
        from flask import current_app
        config = current_app.config
    try:
        return max(0, int(config.get("NEWS_SCORE_THINKING_TOKENS")
                          if config.get("NEWS_SCORE_THINKING_TOKENS")
                          is not None else NEWS_SCORE_THINKING_DEFAULT))
    except (TypeError, ValueError):
        return NEWS_SCORE_THINKING_DEFAULT


def score_output_cap(articles, per_article, thinking=0):
    """The output cap of a scoring call over *articles* articles, with
    *thinking* tokens of room for a model that thinks first."""
    return (int(articles) * int(per_article) + NEWS_SCORE_TOKENS_MARGIN
            + int(thinking or 0))


def _entry_value(entry, size):
    """(n, (score, reason)) of one complete scoring entry, or None."""
    if not isinstance(entry, dict):
        return None
    try:
        n, score = int(entry.get("n")), int(entry.get("score"))
    except (TypeError, ValueError):
        return None
    if not 1 <= n <= size:
        return None
    reason = " ".join(str(entry.get("reason") or "").split())
    return n, (max(1, min(10, score)), reason[:NEWS_SCORE_REASON_CHARS])


def salvage_scores(text, size):
    """The entries of a scoring answer that are complete, read in order
    up to the first one that is not ({n, reason, score} each): what an
    answer cut off at its output cap still says."""
    out = {}
    text = text or ""
    start = text.find("[", text.find('"scores"'))
    if start < 0:
        return out
    decoder = json.JSONDecoder()
    pos = start + 1
    while pos < len(text):
        while pos < len(text) and text[pos] in " \t\r\n,":
            pos += 1
        if pos >= len(text) or text[pos] != "{":
            break
        try:
            entry, pos = decoder.raw_decode(text, pos)
        except ValueError:
            break
        if not isinstance(entry, dict) or not {"n", "reason", "score"} <= set(entry):
            break
        found = _entry_value(entry, size)
        if found is not None:
            out[found[0]] = found[1]
    return out


def parse_scores(resp, size):
    """{local number: (score, reason)} of one batch's answer; scores
    clamped to 1-10, reasons cut to NEWS_SCORE_REASON_CHARS, numbers
    outside 1..*size* ignored. Raises ValueError for an answer that is not
    the promised object (the batch is tried again)."""
    if resp.get("refused") or resp.get("truncated"):
        raise ValueError("scoring answer refused or cut off")
    data = json.loads(resp.get("content") or "")
    if not isinstance(data, dict) or not isinstance(data.get("scores"), list):
        raise ValueError("scoring answer lacks a scores list")
    out = {}
    for entry in data["scores"]:
        found = _entry_value(entry, size)
        if found is not None:
            out[found[0]] = found[1]
    return out


def score_articles(prefix, refs, call, batch_size, pool=NEWS_SCORE_POOL,
                   deadline=NEWS_SCORE_DEADLINE_SECONDS, instructions=None,
                   per_article=80, thinking=0):
    """Score every article of *refs* ({n: ref}) in batches of
    *batch_size*: each call is *prefix* plus its batch (score_batch_message)
    through *call* ((messages, seconds left, output cap) -> response; it
    runs in worker threads, so it sets up what it needs, the app context
    included, and logs its own cost row the moment its response arrives,
    also one that arrives after the deadline). Each call's output is
    capped at score_output_cap(batch, *per_article*, *thinking*). Every
    batch runs on a worker thread and the step waits for none of them past
    *deadline* seconds: the first batch alone (it writes the prompt cache),
    then the rest at most *pool* at a time. A call still running then is
    left to finish on its own (its cost row is its own).
    An answer that fails, is cut off at the cap or does not parse fails
    the attempt, and the batch is tried once more, never once the deadline
    has passed; when both fail, the complete entries an attempt did give
    (salvage_scores, the better of the two) are kept and only the rest of
    the batch is unscored. Returns (scores {n: score, 0 for a number left
    out or unscored}, responses collected in time, failed batch count,
    unscored list numbers, reasons {n: the model's short reason})."""
    import time as _time
    from concurrent.futures import ThreadPoolExecutor, wait
    order = sorted(refs)
    batches = [order[i:i + batch_size]
               for i in range(0, len(order), batch_size)]
    ends_at = _time.monotonic() + deadline
    responses, results = [], {}

    def run(index):
        numbers = batches[index]
        msgs = list(prefix) + [score_batch_message(
            [refs[n] for n in numbers], instructions)]
        got, salvaged = [], {}
        cap = score_output_cap(len(numbers), per_article, thinking)
        for _attempt in range(2):
            left = ends_at - _time.monotonic()
            if left <= 0:
                break
            try:
                resp = call(msgs, left, cap)
            except Exception as e:  # noqa: BLE001 - tried again, then 0
                log.warning("News scoring batch %d failed (%s)", index,
                            type(e).__name__)
                continue
            got.append(resp)
            try:
                return index, (parse_scores(resp, len(numbers)), True), got
            except (TypeError, ValueError) as e:
                log.warning("News scoring batch %d unreadable or cut off "
                            "(%s)", index, type(e).__name__)
                partial = salvage_scores(resp.get("content"), len(numbers))
                if len(partial) > len(salvaged):
                    salvaged = partial
        return index, (salvaged, False), got

    def collect(futures):
        done, pending = wait(futures,
                             timeout=max(0.0, ends_at - _time.monotonic()))
        for future in done:
            index, found, got = future.result()
            results[index] = found
            responses.extend(got)
        for future in pending:
            future.cancel()

    executor = ThreadPoolExecutor(max_workers=max(1, pool),
                                  thread_name_prefix="news-score")
    try:
        if batches:
            collect([executor.submit(run, 0)])
        rest = list(range(1, len(batches)))
        if rest and _time.monotonic() < ends_at:
            collect([executor.submit(run, i) for i in rest])
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
    scores, reasons, unscored, failed = {}, {}, [], 0
    for index, numbers in enumerate(batches):
        found, complete = results.get(index) or ({}, False)
        if not complete:
            failed += 1
        missing = 0
        for local, n in enumerate(numbers, start=1):
            entry = found.get(local)
            if entry is None:
                if complete:
                    missing += 1  # the model left it out: judged, 0
                else:
                    unscored.append(n)  # never judged: stays listable
                scores[n] = 0
                continue
            scores[n], reasons[n] = entry
        if missing:
            log.info("News scoring batch %d left out %d numbers (scored 0)",
                     index, missing)
    return scores, responses, failed, unscored, reasons


def shortlist_from_scores(scores, refs, minimum=NEWS_SCORE_MIN,
                          limit=NEWS_SHORTLIST_MAX):
    """The list numbers to read in step 2: the *limit* best with a score of
    at least *minimum* (equal scores: the newer first), in list order."""
    eligible = [n for n, score in scores.items()
                if score >= minimum and n in refs]
    eligible.sort(key=lambda n: (-scores[n],
                                 -(refs[n].get("published_at")
                                   or datetime.min).timestamp()
                                 if refs[n].get("published_at") else 0))
    return sorted(eligible[:limit])


def estimate_scoring_usd(model_id, prefix_tokens, list_tokens, batches,
                         articles, per_article=80, thinking=0):
    """The most the scoring calls can cost: the prefix once per batch (at
    the full input price: no cache discount assumed), the list once, and
    every call's whole output cap (score_output_cap)."""
    from backend.utils.cost import calculate_llm_cost_microdollars
    output = (int(articles) * int(per_article)
              + int(batches) * (NEWS_SCORE_TOKENS_MARGIN + int(thinking or 0)))
    return calculate_llm_cost_microdollars(
        model_id, prefix_tokens * batches + list_tokens, output) / 1e6


def scoring_fits_spend_limit(user, config, estimate_usd):
    """Whether the glean's estimated cost (the scoring and the second step
    after it) still fits under every ceiling that applies to *user*: the
    trial's, an alpha tester's free month's or a free period's, and the
    account's limit over the paid period or the month
    (spend.ceiling_reached, the rule the stored block is set by), where a
    per-user ceiling can apply at all (spend._per_user_cap_on, as for the
    block's refresh when the task starts). Recorded spend only: another
    glean of the account still running counts as its cost rows arrive."""
    from backend.utils import spend
    if user is None or not spend._per_user_cap_on(config):
        return True
    return not spend.ceiling_reached(
        user, config,
        extra_microdollars=spend._usd_to_microdollars(estimate_usd))
