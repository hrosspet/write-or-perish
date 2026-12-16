"""The World risks glean (NEWS_GLEAN_V1; for admins, and with
WORLD_RISKS_FOR_ALL for every account inside Glean's rollout gate).

The third of Glean's sources (utils/glean_sources.py): the items of the
Sentinel monitor's newest daily digest (utils/sentinel.py fetches them),
read against the user's profile, intentions and conversation. It runs on
the news glean's machinery (utils/news_glean.py) with its own parts:

  - the prompt 'read_world_risks' with {world_risks} where the news
    prompt has {news_items}; its scoring step 'read_world_risks_score';
  - the list: every item of the newest digest (the report's and the ones
    Sentinel kept that day), newest first, less the user's earlier picks
    and what the thread's earlier World risks gleans listed; each item is
    its source, time, title and Sentinel's summary, marked as Sentinel's;
  - step 1 scores them in batches like the news (NEWS_SCORE_BATCH), the
    best NEWS_SHORTLIST_MAX with at least NEWS_SCORE_MIN go to step 2,
    which reads the same summaries (no page is fetched);
  - picks are FeedPick kind 'world_risk' on WORLD_RISK_PICK_SOURCE rows
    whose content is Sentinel's summary.

The prompt is personal like every glean: the user's profile and
intentions decide; Sentinel already judged these items important for the
world, and that judgement is not repeated, with one exception with a high
bar (a development grave enough that it concerns everyone; the pick's
note then says so).
"""
from backend.utils import news_glean
from backend.utils.reference_log import KIND_WORLD_RISK

SOURCE = "world_risks"
PROMPT_KEY = news_glean.WORLD_RISKS_PROMPT_KEY
SCORE_KEY = "read_world_risks_score"
FURTHER_MARKER = news_glean.WORLD_RISKS_FURTHER_MARKER
PICK_KIND = KIND_WORLD_RISK

NONE_CODE = "world_risks_empty"
NONE_MESSAGE = ("There are no items from Sentinel yet. The digest is "
                "fetched twice a day once an admin has signed in to "
                "Sentinel.")
DONE_CODE = "world_risks_done"
DONE_MESSAGE = ("You've gleaned through all of Sentinel's latest digest. A "
                "new one comes once a day.")
DENIED_MESSAGE = "World risks is not available on your account."
NOTHING_TODAY = ("Nothing in Sentinel's latest digest looks like it bears "
                 "on your profile, your intentions or this conversation.")

STEP_TWO_NOTE = (
    "[The list above is a shortlist of Sentinel's latest digest, kept from "
    "its items in a first, broad pass. Each item carries Sentinel's own "
    "summary. Base each reason on what the summary says, not on what the "
    "title suggests. Pick one item per development. Answer with a verdict "
    "and the picks, as the instructions above say.]")
READ_AGAIN_TURN = (
    "Glean Sentinel's digest again: the list above now holds items that "
    "none of the earlier lists in this conversation had, and none I have "
    "already been shown. Go through them against everything above: your "
    "earlier picks, my marks on them, and whatever I have written since. "
    "Answer in the same shape, a verdict and the picks.")
CHAT_TURN_NOTE = (
    "[This turn is a conversation about the picks above, not another "
    "gleaning: Sentinel's items are not in this turn, and the answer is an "
    "ordinary reply to the last message, not a verdict with picks.]")


def _schema():
    """The news glean's answer schema (the tweet feed's fields), described
    for Sentinel's items."""
    import copy
    schema = copy.deepcopy(news_glean.NEWS_FEED_SCHEMA)
    props = schema["properties"]
    props["verdict"]["description"] = (
        "One short paragraph: is there anything in Sentinel's latest digest "
        "worth the reader's time, and why or why not. Name an item by its "
        "title or its source, never by its number: the reader never sees "
        "the numbers.")
    props["picks"]["description"] = (
        f"The items worth the reader's time, best first, at most "
        f"{news_glean.MAX_NEWS_PICKS}, one per development. Do not pad: a "
        "few or none is a valid answer.")
    item = props["picks"]["items"]["properties"]
    item["n"]["description"] = ("The item's number in the list, e.g. 12 "
                                "for [#12].")
    item["qt"]["description"] = (
        "One or two sentences in your own voice, addressed to the reader: "
        "why this development matters to them, which intention, open "
        "question or part of their profile it bears on, and what knowing it "
        "would change. For a development picked because it concerns "
        "everyone, say so plainly. Shown above the item.")
    return schema


FEED_SCHEMA = _schema()


def granted(user, config=None):
    """Whether Loore's settings give *user* World risks, before the
    sign-in: NEWS_GLEAN_V1 is on and the user is an admin, or
    WORLD_RISKS_FOR_ALL is on and the user is inside Glean's rollout gate
    (news_glean.source_granted). Separate from News: the source depends
    on the Sentinel monitor's agreement and on one sign-in."""
    return news_glean.source_granted(user, SOURCE, config)


def available(user, config=None):
    """Whether *user* may glean World risks: it is granted to them and a
    Sentinel sign-in is stored."""
    from backend.utils.sentinel import login_state
    return granted(user, config) and login_state(config) is not None


def render_recent_items(exclude_external_ids=(), skip_external_ids=()):
    """The newest digest's items (newest first, numbered from 1), less
    *exclude_external_ids* (the user's earlier picks, counted in
    stats['excluded']) and *skip_external_ids* (listed by the thread's
    earlier World risks gleans). Returns (text, stats, refs) as
    news_glean.render_recent_news does; refs carry via="sentinel"."""
    from backend.models import SentinelItem
    from backend.utils.sentinel import latest_date
    date = latest_date()
    rows = []
    if date:
        rows = (SentinelItem.query
                .filter(SentinelItem.digest_date == date)
                .order_by(SentinelItem.published_at.desc().nullslast(),
                          SentinelItem.id.desc())
                .all())
    exclude = set(exclude_external_ids or ())
    skip = set(skip_external_ids or ())
    refs, excluded, skipped, seen = {}, 0, 0, set()
    for row in rows:
        if row.external_id in exclude:
            excluded += 1
            continue
        if row.external_id in skip:
            skipped += 1
            continue
        if row.external_id in seen:
            continue  # two items of one link: listed once
        seen.add(row.external_id)
        refs[len(refs) + 1] = {
            "item_id": row.id, "external_id": row.external_id,
            "feed_key": "sentinel",
            "feed_title": row.source_name or "Sentinel",
            "title": row.title, "url": row.url,
            "discussion_url": row.discussion_url,
            "summary": row.summary, "published_at": row.published_at,
            "via": "sentinel",
        }
    stats = news_glean._stats_for(refs, 1, excluded, skipped)
    stats.update(source=SOURCE, digest_date=date)
    return news_glean.format_list(refs, stats), stats, refs


def world_risks_window_fields(row):
    """The window line of a World risks reply, for its owner: how many
    items the first step read, how many went on, and where they came
    from (via Sentinel, with its site)."""
    fields = news_glean.news_window_fields(row)
    if fields is None:
        return None
    from backend.models import SentinelItem
    ids = [int(i) for i in (row.item_ids or "").split(",") if i]
    date = None
    if ids:
        from backend.extensions import db
        date = db.session.query(db.func.max(SentinelItem.digest_date)).filter(
            SentinelItem.id.in_(ids[:200])).scalar()
    try:
        from backend.utils.sentinel import site
        where = site()
    except Exception:  # noqa: BLE001 - the link is optional
        where = None
    fields.update(digest_date=date, via="Sentinel", site=where)
    return fields

