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
of a news thread). Admins only while the experiment runs; nothing at all
while NEWS_GLEAN_V1 is off.
"""
import copy
import json
import logging
import re
from datetime import datetime, timedelta

from backend.utils.placeholders import UserExportValidationError
# FeedPick.kind of a news glean's pick (KIND_READ is the tweets').
from backend.utils.reference_log import KIND_NEWS

log = logging.getLogger(__name__)

NEWS_PROMPT_KEY = "read_news"
NEWS_PROMPT_KEYS = (NEWS_PROMPT_KEY,)
# tool_calls_meta entry of a placeholder "Glean news" created inside a
# news thread: the task reads it as a read again (not "_read", which is
# the tweet Glean's and would make the tweets' turn a read too).
NEWS_FURTHER_MARKER = "_news_read"

# {news_items} or {news_items?days=N}.
NEWS_ITEMS_PATTERN = re.compile(r"\{news_items(\?[^}]*)?\}")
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
        if not news_glean_available(user) or not (
                from_news_prompt or getattr(user, "is_admin", False) is True):
            raise NewsItemsValidationError(NEWS_DENIED_MESSAGE)
        parse_news_days(match.group(0))


# ── Who ────────────────────────────────────────────────────────────────

def news_glean_on(config=None):
    """The NEWS_GLEAN_V1 switch."""
    if config is None:
        from flask import current_app
        config = current_app.config
    return bool(config.get("NEWS_GLEAN_V1", False))


def news_glean_available(user, config=None):
    """Whether *user* may glean news: the switch is on and, in this
    experiment, the user is an admin."""
    return (news_glean_on(config) and user is not None
            and getattr(user, "is_admin", False) is True)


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


def news_turn_allowed(user, news_node):
    """Whether the completion task may list the news for *user*, whose
    {news_items} sits on *news_node*: the switch is on and the user may
    glean news; an admin's own experiments (a placeholder typed into an
    entry) included, as for {ca_tweets}."""
    return news_glean_available(user) and (
        getattr(user, "is_admin", False) is True
        or is_news_prompt_node(news_node, user))


def own_news_prompt_above(node, user):
    """Whether *node* or an alive ancestor is a news prompt of *user*'s
    own: then "Glean news" gleans again in that thread."""
    user_id = getattr(user, "id", None)
    seen = set()
    current = node
    while user_id is not None and current is not None \
            and current.id not in seen:
        seen.add(current.id)
        if (current.deleted_at is None
                and (current.human_owner_id or current.user_id) == user_id
                and current.get_prompt_key() in NEWS_PROMPT_KEYS):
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


def find_news_node(node_chain, alive):
    """(the newest alive node of *node_chain* carrying {news_items}, its
    placeholder), or (None, None). *alive*: the task's test for a node
    whose text it may read."""
    found, match = None, None
    for node in node_chain:
        if not alive(node):
            continue
        m = NEWS_ITEMS_PATTERN.search(node.get_content() or "")
        if m:
            found, match = node, m.group(0)
    return found, match


def news_requested(node):
    """Whether "Glean news" created this placeholder inside a news thread
    (NEWS_FURTHER_MARKER). Entry names only, nothing decrypted."""
    from backend.utils.tool_record import entry_names
    return NEWS_FURTHER_MARKER in entry_names(node)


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
    return any(p.kind == KIND_NEWS
               for p in (getattr(node, "feed_picks", None) or []))


def is_news_node(node):
    """A node of a news glean (the prompt or a reply): never 'train', as
    the tweet Glean's nodes (ca_feed.is_feed_node)."""
    if node is None:
        return False
    key = node.get_prompt_key() if hasattr(node, "get_prompt_key") else None
    return key in NEWS_PROMPT_KEYS or is_news_reply(node)


def seen_news_ids(user_id):
    """External ids (canonical-URL hashes) of the articles *user_id* has
    already been shown as a news glean's pick, whatever row carries the
    pick now (a saved clip of it included). Left out of every list."""
    from backend.extensions import db
    from backend.models import ExternalItem, FeedPick
    rows = (db.session.query(ExternalItem.external_id)
            .join(FeedPick, FeedPick.external_item_id == ExternalItem.id)
            .filter(FeedPick.user_id == user_id,
                    FeedPick.kind == KIND_NEWS,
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


def format_entry(n, ref):
    """One article as the list shows it: the number, the outlet, when, the
    title; the feed's summary on the next line. In the second step of a
    two-step glean (a ref with "text_mode"), the article's text when it
    was read, else the description, each marked as which it is."""
    head = f"[#{n}] {ref['feed_title']} · {_stamp(ref['published_at'])} — {ref['title']}"
    summary = (ref.get("summary") or "").strip()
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
    from backend.models import NewsItem
    now = now or datetime.utcnow()
    since = now - timedelta(days=int(days))
    rows = (NewsItem.query
            .filter(NewsItem.published_at >= since)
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
                       listed_external_ids=None):
    """Pin what this reply's list held (NewsRender). Adds to the session or
    updates the reply's row; the caller's next commit lands it, before
    the call."""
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
    # Of the list as sent (after any cut to the prompt's budget).
    modes = [refs[n].get("text_mode") for n in order]
    row.text_count = (sum(1 for m in modes if m == "text")
                      if any(modes) else None)
    row.text_missing_count = (sum(1 for m in modes if m == "description")
                              if any(modes) else None)
    row.created_at = datetime.utcnow()
    db.session.add(row)
    return row


# ── The picks ──────────────────────────────────────────────────────────

def find_article_row(user_id, external_id):
    """The user's row for the article: their saved clip of it first, else
    an earlier news pick's row. None when there is none."""
    from backend.models import ExternalItem, NEWS_PICK_SOURCE
    from backend.utils.web_clip import SOURCE_WEB_CLIP
    rows = (ExternalItem.query
            .filter(ExternalItem.user_id == user_id,
                    ExternalItem.source.in_((SOURCE_WEB_CLIP,
                                             NEWS_PICK_SOURCE)),
                    ExternalItem.external_id == external_id)
            .order_by(ExternalItem.id.asc()).all())
    saved = [r for r in rows if r.is_saved]
    if saved:
        return saved[0]
    return rows[0] if rows else None


def save_news_picks(user_id, node, picks, picked_by=None):
    """Persist one reply's picks: an ExternalItem per article (the user's
    own row for it, else a new NEWS_PICK_SOURCE row: not a saved
    reference) and a FeedPick (kind 'news') per article. Idempotent per
    reply. Refused (ReadBeforeDeletion) when the user's "Delete all my
    content" came after the glean was asked for. Adds to the session; the
    caller commits. Returns the FeedPick rows in rank order."""
    from backend.extensions import db
    from backend.models import ExternalItem, FeedPick, NEWS_PICK_SOURCE
    from backend.utils.hidden_rows import (
        ReadBeforeDeletion, read_before_deletion,
    )
    from backend.utils.reference_log import stamp_prior
    if read_before_deletion(user_id, getattr(node, "created_at", None)):
        raise ReadBeforeDeletion(f"user {user_id}: content deleted since "
                                 "the news glean was asked for")
    existing = (FeedPick.query.filter_by(node_id=node.id, kind=KIND_NEWS)
                .order_by(FeedPick.rank.asc()).all())
    if existing:
        return existing
    render = getattr(node, "news_render", None)
    decided_at = ((render.created_at if render is not None else None)
                  or node.created_at or datetime.utcnow())
    rows = []
    for pick in picks:
        ref = pick["ref"]
        item = find_article_row(user_id, ref["external_id"])
        if item is None:
            item = ExternalItem(
                user_id=user_id, source=NEWS_PICK_SOURCE,
                external_id=ref["external_id"], title=ref["title"][:512],
                author_name=(ref.get("feed_title") or "")[:128] or None,
                url=ref["url"][:512], posted_at=ref.get("published_at"),
                # What a public feed published.
                public_source=True,
            )
            item.set_content(ref.get("summary") or "")
            db.session.add(item)
            db.session.flush()
        row = FeedPick(
            user_id=user_id, node_id=node.id, external_item_id=item.id,
            kind=KIND_NEWS, rank=pick["rank"], relevance=pick["relevance"],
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


def collect_news_reply(node, resp, refs):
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
    rows = save_news_picks(node.human_owner_id, node, picks[:MAX_NEWS_PICKS])
    resp["content"] = render_feed_reply(
        verdict or "Nothing in today's news would change what you do next.",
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


def nothing_today(resp):
    """A first step that kept nothing ends the glean: its own response
    (billed, so its cost is logged by the finalize) carrying the reply the
    collect renders, the verdict alone."""
    out = dict(resp)
    out["content"] = json.dumps({"verdict": NOTHING_TODAY, "picks": []})
    return out


def second_step_list(refs, kept, stats, now=None, fetch_texts=None):
    """The second step's list: the kept articles of the first step's
    *refs*, in the same order, renumbered from 1, each with its text when
    it was read (fetched now for those that need it, utils/news_text) or
    its description. The text is model input only: nothing here writes it
    to a user's row. Commits what was read to the shared rows. Returns
    (text, stats, refs)."""
    from backend.extensions import db
    from backend.models import NewsItem
    from backend.utils import news_text
    ids = [refs[n]["item_id"] for n in kept]
    rows = {r.id: r for r in NewsItem.query.filter(NewsItem.id.in_(ids)).all()}
    (fetch_texts or news_text.ensure_texts)(
        [rows[i] for i in ids if i in rows], now=now)
    db.session.commit()
    refs2 = {}
    for n in kept:
        ref = dict(refs[n])
        row = rows.get(ref["item_id"])
        text = row.text if row is not None and row.text_status in (
            news_text.HAVE_TEXT) else None
        if row is not None:
            ref["published_at"] = row.published_at
        if text:
            ref["text"] = text[:news_text.NEWS_TEXT_CHARS]
            ref["text_mode"] = "text"
        else:
            ref["text_mode"] = "description"
        refs2[len(refs2) + 1] = ref
    stats2 = dict(_stats_for(refs2, stats.get("days") or 1,
                             stats.get("excluded") or 0,
                             stats.get("skipped") or 0))
    stats2.update(
        list_count=len(refs), shortlist_count=len(refs2),
        text_count=sum(1 for r in refs2.values() if r["text_mode"] == "text"),
        text_missing_count=sum(1 for r in refs2.values()
                               if r["text_mode"] == "description"))
    return format_list(refs2, stats2), stats2, refs2


def replace_list(messages, old_text, new_text):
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
                    {"type": "text", "text": NEWS_STEP_TWO_NOTE}]})
                return True
    return False
