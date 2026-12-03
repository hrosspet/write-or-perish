"""The Glean menu's People line carries the day's tweet count (NEWS_GLEAN_V1)."""
import flask
import pytest

from backend.utils import ca_feed, glean_sources


@pytest.fixture
def app():
    return flask.Flask("people-count")


def test_people_line_has_the_count(app, monkeypatch):
    monkeypatch.setattr(ca_feed, "day_tweet_count", lambda d, now=None: 5661)
    with app.app_context():
        assert glean_sources.waiting(glean_sources.PEOPLE) == "5,661 tweets, last day"


def test_people_line_without_a_snapshot(app, monkeypatch):
    monkeypatch.setattr(ca_feed, "day_tweet_count", lambda d, now=None: None)
    with app.app_context():
        assert glean_sources.waiting(glean_sources.PEOPLE) == "tweets, last day"


def test_people_line_when_the_count_fails(app, monkeypatch):
    def boom(d, now=None):
        raise RuntimeError("no parquet")
    monkeypatch.setattr(ca_feed, "day_tweet_count", boom)
    with app.app_context():
        assert glean_sources.waiting(glean_sources.PEOPLE) == "tweets, last day"


def test_count_is_scanned_once_per_export(tmp_path, monkeypatch):
    from backend.utils import community_archive as ca
    calls = []
    monkeypatch.setattr(ca_feed, "glean_source_dir", lambda d, days=1, now=None: d)
    monkeypatch.setattr(ca, "snapshot_export_id", lambda d: "export-1")
    monkeypatch.setattr(ca, "count_recent_tweets",
                        lambda d, days=1: calls.append(1) or 42)
    monkeypatch.setattr(ca_feed, "_alert_config", lambda: {})
    import backend.utils.provider_alerts as pa
    monkeypatch.setattr(pa, "_redis", lambda cfg: None)
    ca_feed._day_count_memo.clear()
    assert ca_feed.day_tweet_count(tmp_path) == 42
    assert ca_feed.day_tweet_count(tmp_path) == 42
    assert len(calls) == 1
    ca_feed._day_count_memo.clear()
