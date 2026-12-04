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

The Sentinel monitor's digest, for the World risks glean
(utils/sentinel.py):

    flask news-sentinel-login
        signs this instance in to Sentinel (SENTINEL_SITE): prints the
        page and the code to approve there, waits, and stores the session
        encrypted. Nothing secret is printed.
    flask news-sentinel-logout
        ends the session on the site and forgets it.
    flask news-sentinel-fetch
        fetches the newest digest and that day's kept items once, whatever
        the switch says, and prints how many items it stored.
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
    from backend.utils.news_feeds import (
        FEED_FAILING_AFTER, collect, describe_duration)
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
            line = f"{r['key']:24s} FAILED  {r['error']}"
            since = r.get("failing_since")
            if since and datetime.utcnow() - since >= FEED_FAILING_AFTER:
                line += ("  (no success for "
                         f"{describe_duration(datetime.utcnow() - since)})")
            click.echo(line)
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


@click.command("news-sentinel-login")
@with_appcontext
def news_sentinel_login_command():
    """Sign this instance in to the Sentinel monitor (device sign-in)."""
    from backend.utils.sentinel import SentinelError, sign_in, site
    try:
        click.echo(f"Signing in to {site()}")
        role = sign_in(click.echo)
    except SentinelError as e:
        raise click.ClickException(str(e))
    click.echo(f"Signed in{f' (role: {role})' if role else ''}. The digest "
               "is fetched twice a day while NEWS_GLEAN_V1 is on; "
               "`flask news-sentinel-fetch` fetches it now.")


@click.command("news-sentinel-logout")
@with_appcontext
def news_sentinel_logout_command():
    """End this instance's Sentinel session and forget it."""
    from backend.utils.sentinel import sign_out
    stored, ended = sign_out()
    if not stored:
        click.echo("No Sentinel sign-in was stored.")
    elif ended:
        click.echo("Signed out: the session was ended on the site and "
                   "forgotten here.")
    else:
        click.echo("Forgotten here; the site did not confirm the end of "
                   "the session.")


@click.command("news-sentinel-fetch")
@with_appcontext
def news_sentinel_fetch_command():
    """Fetch the Sentinel monitor's newest digest once."""
    from backend.utils.sentinel import fetch, latest_items_count
    result = fetch()
    status = result.get("status")
    if status == "no_sign_in":
        raise click.ClickException(
            "No Sentinel sign-in is stored: run flask news-sentinel-login")
    if status == "expired":
        raise click.ClickException(
            "The Sentinel sign-in has expired: run flask "
            "news-sentinel-login again")
    if status == "failed":
        raise click.ClickException(f"The fetch failed: {result.get('error')}")
    click.echo(
        f"{status}: {result.get('new', 0)} new and "
        f"{result.get('updated', 0)} updated items "
        f"({result.get('report_items', 0)} in the report, "
        f"{result.get('kept_items', 0)} kept), "
        f"{result.get('malformed', 0)} malformed left out; "
        f"{latest_items_count()} items in the newest digest")
