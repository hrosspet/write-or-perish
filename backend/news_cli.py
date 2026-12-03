"""CLI for the news collector (NEWS_GLEAN_V1, experimental;
backend/utils/news_feeds.py).

    flask news-fetch
        runs the collector once over every feed in backend/news_feeds.py,
        whatever the switch says (so it can be tried without beat), and
        prints each feed's outcome: new articles stored, articles listed
        in the feed, or the failure's label. Then how many old articles
        were deleted and how many the table holds from the last day.
    flask news-fetch --feed KEY [--feed KEY ...]
        only those feeds, a source that is off included (to try it).
"""
from datetime import datetime, timedelta

import click
from flask.cli import with_appcontext


@click.command("news-fetch")
@click.option("--feed", "feed_keys", multiple=True,
              help="Only this feed (its key in backend/news_feeds.py); "
                   "may be given more than once.")
@with_appcontext
def news_fetch_command(feed_keys):
    """Fetch the news feeds once and print per-feed counts."""
    from backend.models import NewsItem
    from backend.news_feeds import NEWS_FEEDS, enabled_feeds
    from backend.utils.news_feeds import collect
    # Every source that is on; a source named with --feed even when off.
    feeds = enabled_feeds()
    if feed_keys:
        known = {f["key"]: f for f in NEWS_FEEDS}
        unknown = [k for k in feed_keys if k not in known]
        if unknown:
            raise click.ClickException(
                f"unknown feed(s): {', '.join(unknown)}")
        feeds = [known[k] for k in feed_keys]
    result = collect(feeds)
    if result.get("skipped"):
        raise click.ClickException(
            "another collector run is in progress (the beat job or another "
            "news-fetch); try again when it has finished")
    for r in result["feeds"]:
        if r["status"] == "error":
            click.echo(f"{r['key']:24s} FAILED  {r['error']}")
        elif r["status"] == "not_modified":
            click.echo(f"{r['key']:24s} not modified")
        else:
            click.echo(f"{r['key']:24s} {r['new']:4d} new of {r['listed']:4d}")
    failed = sum(1 for r in result["feeds"] if r["status"] == "error")
    day = NewsItem.query.filter(
        NewsItem.published_at >= datetime.utcnow() - timedelta(days=1)).count()
    click.echo(
        f"{len(result['feeds']) - failed} feeds fetched, {failed} failed, "
        f"{sum(r['new'] for r in result['feeds'])} new articles, "
        f"{result['pruned']} old ones deleted; {day} articles from the "
        "last day stored")
