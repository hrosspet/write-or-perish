"""The Glean menu's People line carries the day's tweet count
(NEWS_GLEAN_V1). A request never counts: it reads the number a background
task stored, and only for a user inside the experiment."""
import time

import pytest

from backend.utils import ca_feed, glean_sources
import backend.utils.provider_alerts as provider_alerts


class FakeRedis:
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.data:
            return None
        self.data[key] = str(value).encode()
        return True


@pytest.fixture
def redis(monkeypatch):
    client = FakeRedis()
    monkeypatch.setattr(provider_alerts, "_redis", lambda config: client)
    monkeypatch.setattr(ca_feed, "_alert_config", lambda: {})
    return client


@pytest.fixture
def inside(monkeypatch):
    monkeypatch.setattr(glean_sources, "choice_applies", lambda user, config=None: True)


def _no_scan(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a request must not count")
    monkeypatch.setattr(ca_feed, "day_tweet_count", boom)


def test_line_shows_the_stored_count_without_counting(redis, inside, monkeypatch):
    _no_scan(monkeypatch)
    redis.set(ca_feed.DAY_COUNT_KEY, f"5661|{int(time.time())}")
    asked = []
    monkeypatch.setattr(glean_sources, "_ask_people_count", lambda: asked.append(1))
    assert glean_sources.waiting(glean_sources.PEOPLE, user=object()) == "5,661 tweets, last day"
    assert asked == []


def test_no_stored_count_asks_once_and_shows_the_plain_line(redis, inside, monkeypatch):
    _no_scan(monkeypatch)
    asked = []
    monkeypatch.setattr(glean_sources, "_ask_people_count", lambda: asked.append(1))
    assert glean_sources.waiting(glean_sources.PEOPLE, user=object()) == "tweets, last day"
    assert glean_sources.waiting(glean_sources.PEOPLE, user=object()) == "tweets, last day"
    assert asked == [1]


def test_an_old_count_is_shown_and_counted_again(redis, inside, monkeypatch):
    old = int(time.time()) - ca_feed.DAY_COUNT_FRESH_SECONDS - 5
    redis.set(ca_feed.DAY_COUNT_KEY, f"42|{old}")
    asked = []
    monkeypatch.setattr(glean_sources, "_ask_people_count", lambda: asked.append(1))
    assert glean_sources.waiting(glean_sources.PEOPLE, user=object()) == "42 tweets, last day"
    assert asked == [1]


def test_outside_the_experiment_nothing_is_read_or_asked(redis, monkeypatch):
    monkeypatch.setattr(glean_sources, "choice_applies", lambda user, config=None: False)
    redis.set(ca_feed.DAY_COUNT_KEY, f"5661|{int(time.time())}")
    asked = []
    monkeypatch.setattr(glean_sources, "_ask_people_count", lambda: asked.append(1))
    assert glean_sources.waiting(glean_sources.PEOPLE, user=object()) == "tweets, last day"
    assert glean_sources.waiting(glean_sources.PEOPLE) == "tweets, last day"
    assert asked == []


def test_without_redis_the_plain_line(inside, monkeypatch):
    monkeypatch.setattr(provider_alerts, "_redis", lambda config: None)
    monkeypatch.setattr(ca_feed, "_alert_config", lambda: {})
    assert glean_sources.waiting(glean_sources.PEOPLE, user=object()) == "tweets, last day"


def test_the_task_body_stores_the_count(redis, tmp_path, monkeypatch):
    monkeypatch.setattr(ca_feed, "day_tweet_count", lambda d, now=None: 23312)
    assert ca_feed.store_day_tweet_count(tmp_path) == 23312
    assert ca_feed.stored_day_tweet_count() == 23312
