"""Redis-backed conversation store and rate limiter paths.

Uses fakeredis (dev dependency) when available and falls back to a small
in-memory stub with the same command surface (including pipelines), so
these paths are covered even in a minimal environment. No real Redis
server is contacted: the app's Redis client factory is monkeypatched.
"""

import pytest

try:
    import fakeredis

    def make_redis():
        return fakeredis.FakeRedis(decode_responses=True)

except ImportError:  # pragma: no cover - exercised only without the dev extra

    class StubPipeline:
        def __init__(self, client):
            self.client = client
            self.ops = []

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def watch(self, key):
            return True

        def multi(self):
            return True

        def get(self, key):
            return self.client.get(key)

        def set(self, key, value, ex=None):
            self.ops.append(lambda: self.client.set(key, value, ex=ex))
            return self

        def incr(self, key):
            self.ops.append(lambda: self.client.incr(key))
            return self

        def expire(self, key, seconds):
            self.ops.append(lambda: self.client.expire(key, seconds))
            return self

        def execute(self):
            return [op() for op in self.ops]

    class StubRedis:
        def __init__(self):
            self.data = {}
            self.expiries = {}

        def get(self, key):
            return self.data.get(key)

        def set(self, key, value, ex=None):
            self.data[key] = value
            if ex is not None:
                self.expiries[key] = ex
            return True

        def delete(self, key):
            return int(self.data.pop(key, None) is not None)

        def incr(self, key):
            self.data[key] = str(int(self.data.get(key, "0")) + 1)
            return int(self.data[key])

        def expire(self, key, seconds):
            self.expiries[key] = seconds
            return True

        def ttl(self, key):
            return self.expiries.get(key, -1)

        def keys(self, pattern="*"):
            return list(self.data)

        def pipeline(self):
            return StubPipeline(self)

    def make_redis():
        return StubRedis()


@pytest.fixture
def fake_redis(app_mod, monkeypatch):
    client = make_redis()
    monkeypatch.setattr(app_mod, "_redis_client", lambda: client)
    return client


@pytest.fixture
def redis_store(app_mod, fake_redis):
    return app_mod.ConversationStore(max_turns=3)


def contents(history):
    return [(item["role"], item["content"]) for item in history]


def test_redis_store_round_trip(redis_store, conversation_id):
    redis_store.append("tenant-a", conversation_id, "hello", "hi there")
    assert contents(redis_store.get("tenant-a", conversation_id)) == [
        ("user", "hello"),
        ("assistant", "hi there"),
    ]


def test_redis_store_isolates_tenants_and_users(redis_store, conversation_id):
    redis_store.append("tenant-a", conversation_id, "secret a", "reply a", subject="alice")
    assert redis_store.get("tenant-b", conversation_id, subject="alice") == []
    assert redis_store.get("tenant-a", conversation_id, subject="bob") == []
    assert redis_store.get("tenant-a", conversation_id, subject="alice")


def test_redis_store_sets_ttl(redis_store, fake_redis, conversation_id):
    redis_store.ttl = 3600
    redis_store.append("tenant-a", conversation_id, "hello", "hi")
    keys = fake_redis.keys("*")
    assert len(keys) == 1
    assert 0 < fake_redis.ttl(keys[0]) <= 3600


def test_redis_key_does_not_leak_tenant_user_or_conversation_id(redis_store, fake_redis, conversation_id):
    redis_store.append("tenant-a", conversation_id, "hello", "hi", subject="alice")
    (key,) = fake_redis.keys("*")
    assert "tenant-a" not in key
    assert "alice" not in key
    assert conversation_id not in key


def test_redis_store_clear(redis_store, conversation_id):
    redis_store.append("tenant-a", conversation_id, "hello", "hi")
    redis_store.clear("tenant-a", conversation_id)
    assert redis_store.get("tenant-a", conversation_id) == []


def test_redis_store_turn_cap(redis_store, conversation_id):
    for i in range(5):
        redis_store.append("tenant-a", conversation_id, f"u{i}", f"a{i}")
    history = redis_store.get("tenant-a", conversation_id)
    assert len(history) == 6  # max_turns=3 pairs
    assert contents(history)[0] == ("user", "u2")


def test_redis_store_tolerates_corrupt_value(redis_store, fake_redis, conversation_id):
    redis_store.append("tenant-a", conversation_id, "hello", "hi")
    (key,) = fake_redis.keys("*")
    fake_redis.set(key, "not-json{")
    assert redis_store.get("tenant-a", conversation_id) == []


@pytest.fixture
def redis_limiter(app_mod, fake_redis):
    limiter = app_mod.RateLimiter()
    limiter.limit = 2
    return limiter


def test_redis_rate_limiter_allows_then_blocks(redis_limiter):
    assert redis_limiter.allow("tenant-a")[0] is True
    assert redis_limiter.allow("tenant-a")[0] is True
    allowed, retry_after = redis_limiter.allow("tenant-a")
    assert allowed is False
    assert 1 <= retry_after <= 60


def test_redis_rate_limiter_is_per_tenant(redis_limiter):
    redis_limiter.allow("tenant-a")
    redis_limiter.allow("tenant-a")
    assert redis_limiter.allow("tenant-a")[0] is False
    assert redis_limiter.allow("tenant-b")[0] is True


def test_redis_rate_limiter_sets_window_expiry(redis_limiter, fake_redis):
    redis_limiter.allow("tenant-a")
    keys = fake_redis.keys("*")
    assert len(keys) == 1
    assert 0 < fake_redis.ttl(keys[0]) <= 61
