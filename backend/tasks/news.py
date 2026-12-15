"""The news collector's beat job (NEWS_GLEAN_V1, experimental): every 30
minutes, read the feeds in backend/news_feeds.py and store their new
articles (utils/news_feeds.collect). Does nothing while the switch is
off. One run takes a GET per feed (about 40), each capped at
NEWS_FETCH_TIMEOUT_SECONDS."""
import logging

from backend.celery_app import celery, flask_app

logger = logging.getLogger(__name__)


@celery.task(name="backend.tasks.news.fetch_news_feeds")
def fetch_news_feeds():
    with flask_app.app_context():
        if not flask_app.config.get("NEWS_GLEAN_V1", False):
            return {"status": "off"}
        from backend.utils.news_feeds import alert_failing_feeds, collect
        result = collect()
        if result.get("skipped"):
            # Another run (beat, or `flask news-fetch`) holds the lock.
            return {"status": "skipped", "reason": result["skipped"]}
        reports = result["feeds"]
        alerted = alert_failing_feeds(reports)
        return {
            "status": "ok",
            "feeds": len(reports),
            "failed": [r["key"] for r in reports if r["status"] == "error"],
            "new": sum(r["new"] for r in reports),
            "pruned": result["pruned"],
            "alerted": alerted,
        }


@celery.task(name="backend.tasks.news.fetch_sentinel_digest")
def fetch_sentinel_digest():
    """The Sentinel monitor's newest digest, for the World risks glean
    (utils/sentinel.py): twice a day, while the switch is on and a
    sign-in is stored. Two GETs."""
    with flask_app.app_context():
        if not flask_app.config.get("NEWS_GLEAN_V1", False):
            return {"status": "off"}
        from backend.utils.sentinel import fetch
        return fetch()


@celery.task(name="backend.tasks.news.count_people_day")
def count_people_day():
    """Count the tweets of the day a Glean would read and leave the number
    for the Glean menu's People line (ca_feed.store_day_tweet_count). One
    scan of the cached export; queued by the menu when its number is
    missing or old, at most once per ten minutes."""
    with flask_app.app_context():
        if not flask_app.config.get("NEWS_GLEAN_V1", False):
            return {"status": "off"}
        from backend.tasks.imports import snapshot_dir_for
        from backend.utils.ca_feed import store_day_tweet_count
        count = store_day_tweet_count(snapshot_dir_for(flask_app.config))
        return {"status": "ok", "tweets": count}
