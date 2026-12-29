"""The Redis commands a live call uses, on fake_redis.FakeRedis: hashes,
one sorted set, a pipeline and a channel (utils/live_call). ``every`` is
every value ever written, so a test can look for words that must not be
there."""
from backend.tests.fake_redis import FakeRedis
from backend.utils import run_locks


class _Pipeline:
    def __init__(self, redis):
        self._redis, self._calls = redis, []

    def __getattr__(self, name):
        def later(*args, **kwargs):
            self._calls.append((name, args, kwargs))
            return self
        return later

    def execute(self):
        return [getattr(self._redis, name)(*args, **kwargs)
                for name, args, kwargs in self._calls]


class _PubSub:
    def __init__(self, redis):
        self._redis, self.waiting = redis, []

    def subscribe(self, channel):
        self._redis.channels.setdefault(channel, []).append(self)

    def get_message(self, timeout=0):
        return self.waiting.pop(0) if self.waiting else None

    def close(self):
        for listeners in self._redis.channels.values():
            if self in listeners:
                listeners.remove(self)


class CallRedis(FakeRedis):
    def __init__(self):
        super().__init__()
        self.hashes, self.sets, self.channels = {}, {}, {}
        self.every, self.woken = [], []

    def set(self, key, value, nx=False, ex=None):
        self.every += [key, str(value)]
        return super().set(key, value, nx=nx, ex=ex)

    def delete(self, *keys):
        return sum(self.data.pop(key, None) is not None for key in keys)

    def hset(self, key, mapping):
        self.every += [key, *mapping, *map(str, mapping.values())]
        self.hashes.setdefault(key, {}).update(
            {k: str(v).encode() for k, v in mapping.items()})

    def hget(self, key, field):
        return self.hashes.get(key, {}).get(field)

    def expire(self, key, seconds):
        return True

    def zremrangebyscore(self, key, low, high):
        kept = {m: s for m, s in self.sets.get(key, {}).items() if s > high}
        self.sets[key] = kept

    def zadd(self, key, mapping):
        self.sets.setdefault(key, {}).update(mapping)

    def zcard(self, key):
        return len(self.sets.get(key, {}))

    def zrange(self, key, first, last, withscores=False):
        assert (first, last) == (0, -1)
        members = sorted(self.sets.get(key, {}).items(), key=lambda m: m[1])
        return [(m.encode(), score) if withscores else m.encode()
                for m, score in members]

    def zrem(self, key, *members):
        for member in members:
            self.sets.get(key, {}).pop(member, None)

    def pipeline(self, transaction=True):
        return _Pipeline(self)

    def publish(self, channel, message):
        self.every += [channel, str(message)]
        self.woken.append(channel)
        for listener in self.channels.get(channel, []):
            listener.waiting.append({"type": "message", "data": message})

    def pubsub(self, ignore_subscribe_messages=False):
        return _PubSub(self)


def install(monkeypatch):
    fake = CallRedis()
    monkeypatch.setattr(run_locks, "_client", lambda: fake)
    return fake
