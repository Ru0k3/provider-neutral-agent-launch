"""Coverage for conversation store, Redis paths, and rate limiter.

All Redis interaction goes through the in-memory fakes below: no server is
contacted, and the app's client factory is monkeypatched per test. Fresh
store/limiter objects per test plus unique conversation IDs keep tests
isolated; the module-level Redis cache is snapshot/restored where touched.
"""

import hashlib
import json
from types import SimpleNamespace

import pytest
import redis


# --------------------------------------------------------------------- fakes
class FakePipeline:
    def __init__(self, client):
        self.client = client
        self.ops = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def watch(self, key):
        self.client.calls.append(("watch", key))
        self.ops.clear()
        self.client._maybe_fail("watch")
        return True

    def get(self, key):
        self.client.calls.append(("pipe_get", key))
        self.client._maybe_fail("pipe_get")
        return self.client.data.get(key)

    def multi(self):
        self.client.calls.append(("multi",))
        self.client._maybe_fail("multi")
        return True

    def set(self, key, value, ex=None):
        self.client.calls.append(("pipe_set", key, value, ex))
        self.client._maybe_fail("pipe_set")
        self.ops.append(("set", key, value, ex))
        return self

    def incr(self, key):
        self.client.calls.append(("pipe_incr", key))
        self.client._maybe_fail("pipe_incr")
        self.ops.append(("incr", key))
        return self

    def expire(self, key, seconds):
        self.client.calls.append(("pipe_expire", key, seconds))
        self.client._maybe_fail("pipe_expire")
        self.ops.append(("expire", key, seconds))
        return self

    def execute(self):
        self.client.calls.append(("execute",))
        if self.client.failures.get("execute"):
            exc = self.client.failures["execute"].pop(0)
            self.ops.clear()  # queued writes are discarded, as in Redis
            if self.client.execute_failure_hooks:
                self.client.execute_failure_hooks.pop(0)()
            raise exc
        results = []
        for op in self.ops:
            if op[0] == "set":
                _, key, value, ex = op
                self.client.data[key] = value
                if ex is not None:
                    self.client.expiries[key] = ex
                results.append(True)
            elif op[0] == "incr":
                key = op[1]
                self.client.data[key] = str(int(self.client.data.get(key, "0")) + 1)
                results.append(int(self.client.data[key]))
            elif op[0] == "expire":
                self.client.expiries[op[1]] = op[2]
                results.append(True)
        self.ops.clear()
        return results


class FakeRedis:
    """Dict-backed Redis stand-in with per-command failure injection."""

    def __init__(self):
        self.data = {}
        self.expiries = {}
        self.calls = []
        self.failures = {}
        self.execute_failure_hooks = []

    def fail_next(self, name, exc, times=1):
        self.failures.setdefault(name, []).extend([exc] * times)

    def _maybe_fail(self, name):
        if self.failures.get(name):
            raise self.failures[name].pop(0)

    def get(self, key):
        self.calls.append(("get", key))
        self._maybe_fail("get")
        return self.data.get(key)

    def set(self, key, value, ex=None):
        self.calls.append(("set", key, value, ex))
        self._maybe_fail("set")
        self.data[key] = value
        if ex is not None:
            self.expiries[key] = ex
        return True

    def delete(self, key):
        self.calls.append(("delete", key))
        self._maybe_fail("delete")
        self.expiries.pop(key, None)
        return int(self.data.pop(key, None) is not None)

    def pipeline(self):
        self.calls.append(("pipeline",))
        self._maybe_fail("pipeline")
        return FakePipeline(self)

    def call_count(self, name):
        return sum(1 for call in self.calls if call[0] == name)


@pytest.fixture
def fake_redis(app_mod, monkeypatch):
    client = FakeRedis()
    monkeypatch.setattr(app_mod, "_redis_client", lambda: client)
    return client


@pytest.fixture
def redis_store(app_mod, fake_redis):
    return app_mod.ConversationStore(max_turns=3)


@pytest.fixture
def local_store(app_mod, monkeypatch):
    monkeypatch.setattr(app_mod, "_redis_client", lambda: None)
    return app_mod.ConversationStore(max_turns=3)


@pytest.fixture
def clock(app_mod, monkeypatch):
    state = SimpleNamespace(now=float(60 * 20000 + 30))  # 30s into a window
    monkeypatch.setattr(app_mod, "time", SimpleNamespace(time=lambda: state.now))
    return state


def contents(history):
    return [(item["role"], item["content"]) for item in history]


def pair(user, assistant):
    return [
        {"type": "text", "role": "user", "content": user},
        {"type": "text", "role": "assistant", "content": assistant},
    ]


# ---------------------------------------------------------- _normalize_history
@pytest.mark.parametrize("raw", [None, "text", {"role": "user"}, 42, True])
def test_normalize_non_list_returns_empty(app_mod, raw):
    assert app_mod._normalize_history(raw) == []


def test_normalize_filters_invalid_items_and_extra_keys(app_mod):
    raw = [
        "not-a-dict",
        42,
        None,
        {"role": "system", "content": "sys"},
        {"role": "tool", "content": "tool out"},
        {"role": "user", "content": 123},
        {"role": "assistant"},  # missing content
        {"content": "no role"},
        {"role": "user", "content": "keep u", "extra": "dropped", "type": "other"},
        {"role": "assistant", "content": ""},  # empty string is still content
    ]
    assert app_mod._normalize_history(raw) == [
        {"type": "text", "role": "user", "content": "keep u"},
        {"type": "text", "role": "assistant", "content": ""},
    ]


def test_normalize_truncates_content_at_32000(app_mod):
    exact = "x" * 32000
    over = "y" * 32001
    out = app_mod._normalize_history([{"role": "user", "content": exact}, {"role": "assistant", "content": over}])
    assert out[0]["content"] == exact
    assert out[1]["content"] == "y" * 32000


# --------------------------------------------------------------- _trim_history
def test_trim_keeps_only_last_max_turns_pairs(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_HISTORY_CHARS", "64000")
    items = pair("u0", "a0") + pair("u1", "a1") + pair("u2", "a2")
    assert contents(app_mod._trim_history(items, 2)) == [
        ("user", "u1"),
        ("assistant", "a1"),
        ("user", "u2"),
        ("assistant", "a2"),
    ]
    assert app_mod._trim_history(items, 10) == items
    assert app_mod._trim_history([], 3) == []


def test_trim_drops_oldest_pairs_until_under_char_cap(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_HISTORY_CHARS", "1000")
    items = pair("u" * 400, "a" * 400) + pair("u" * 300, "a" * 300) + pair("u2", "a2")
    # 1404 chars -> drop first pair -> 604 chars, stop.
    assert contents(app_mod._trim_history(items, 20)) == [
        ("user", "u" * 300),
        ("assistant", "a" * 300),
        ("user", "u2"),
        ("assistant", "a2"),
    ]


def test_trim_never_drops_final_pair_even_over_char_cap(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_HISTORY_CHARS", "1000")
    items = pair("u" * 5000, "a" * 5000)
    assert app_mod._trim_history(items, 20) == items


def test_trim_odd_item_count_drops_two_at_a_time(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_HISTORY_CHARS", "1000")
    items = pair("u" * 600, "a" * 600) + [{"type": "text", "role": "user", "content": "last"}]
    assert contents(app_mod._trim_history(items, 20)) == [("user", "last")]


def test_trim_invalid_char_cap_env_is_config_error(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_HISTORY_CHARS", "10")  # below the 1000 floor
    with pytest.raises(app_mod.ConfigError):
        app_mod._trim_history(pair("u", "a"), 3)


def test_trim_zero_max_turns_keeps_nothing(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_HISTORY_CHARS", "64000")
    assert app_mod._trim_history(pair("u", "a"), 0) == []


# ------------------------------------------------------------- local store
@pytest.mark.parametrize("bad_id", [None, ""])
def test_local_store_no_conversation_id_is_noop(local_store, bad_id):
    assert local_store.get("tenant-a", bad_id) == []
    local_store.append("tenant-a", bad_id, "u", "a")
    local_store.clear("tenant-a", bad_id)
    assert local_store._local == {}


def test_local_store_round_trip_exact_items(local_store, conversation_id):
    assert local_store.get("tenant-a", conversation_id) == []
    local_store.append("tenant-a", conversation_id, "hello", "hi")
    local_store.append("tenant-a", conversation_id, "again", "sure")
    assert local_store.get("tenant-a", conversation_id) == pair("hello", "hi") + pair("again", "sure")


def test_local_store_isolates_tenant_and_subject(local_store, conversation_id):
    local_store.append("tenant-a", conversation_id, "secret", "reply", subject="alice")
    assert local_store.get("tenant-b", conversation_id, subject="alice") == []
    assert local_store.get("tenant-a", conversation_id, subject="bob") == []
    assert contents(local_store.get("tenant-a", conversation_id, subject="alice")) == [
        ("user", "secret"),
        ("assistant", "reply"),
    ]


def test_local_store_replace_discards_prior_history(local_store, conversation_id):
    local_store.append("tenant-a", conversation_id, "old u", "old a")
    local_store.append("tenant-a", conversation_id, "new u", "new a", replace=True)
    assert local_store.get("tenant-a", conversation_id) == pair("new u", "new a")


def test_local_store_get_returns_copies(local_store, conversation_id):
    local_store.append("tenant-a", conversation_id, "hello", "hi")
    leaked = local_store.get("tenant-a", conversation_id)
    leaked[0]["content"] = "tampered"
    leaked.append({"type": "text", "role": "user", "content": "injected"})
    assert local_store.get("tenant-a", conversation_id) == pair("hello", "hi")


def test_local_store_turn_and_char_caps(local_store, conversation_id, monkeypatch):
    monkeypatch.setenv("MAX_HISTORY_CHARS", "64000")
    for i in range(5):
        local_store.append("tenant-a", conversation_id, f"u{i}", f"a{i}")
    assert contents(local_store.get("tenant-a", conversation_id)) == [
        ("user", "u2"),
        ("assistant", "a2"),
        ("user", "u3"),
        ("assistant", "a3"),
        ("user", "u4"),
        ("assistant", "a4"),
    ]
    # Char cap: three 1200-char pairs under a 1000 cap -> only the last pair
    # survives (the final pair is never dropped).
    monkeypatch.setenv("MAX_HISTORY_CHARS", "1000")
    local_store.max_turns = 20
    for i in range(3):
        local_store.append("tenant-a", conversation_id + "-chars", f"{i}" + "u" * 599, "a" * 600)
    history = local_store.get("tenant-a", conversation_id + "-chars")
    assert contents(history) == [("user", "2" + "u" * 599), ("assistant", "a" * 600)]


def test_local_store_lru_cap_evicts_oldest_and_append_refreshes(local_store, monkeypatch):
    monkeypatch.setenv("MAX_LOCAL_CONVERSATIONS", "10")
    monkeypatch.setenv("MAX_HISTORY_CHARS", "64000")
    for i in range(10):
        local_store.append("tenant-a", f"conv-{i}", "u", "a")
    # Refresh conv-0 via append; conv-1 is now least recently appended.
    local_store.append("tenant-a", "conv-0", "u2", "a2")
    local_store.append("tenant-a", "conv-10", "u", "a")
    assert len(local_store._local) == 10
    assert local_store.get("tenant-a", "conv-1") == []
    assert contents(local_store.get("tenant-a", "conv-0"))[-1] == ("assistant", "a2")
    assert local_store.get("tenant-a", "conv-10") != []
    # A plain get does not refresh: conv-2 is next out despite being read.
    assert local_store.get("tenant-a", "conv-2") != []
    local_store.append("tenant-a", "conv-11", "u", "a")
    assert local_store.get("tenant-a", "conv-2") == []


def test_local_store_clear_only_target(local_store, conversation_id):
    local_store.append("tenant-a", conversation_id, "u", "a", subject="alice")
    local_store.append("tenant-a", conversation_id, "u", "a", subject="bob")
    local_store.clear("tenant-a", conversation_id, subject="alice")
    local_store.clear("tenant-a", "never-existed")  # missing key is fine
    assert local_store.get("tenant-a", conversation_id, subject="alice") == []
    assert local_store.get("tenant-a", conversation_id, subject="bob") == pair("u", "a")


def test_store_ttl_from_env_and_invalid_env(app_mod, monkeypatch):
    monkeypatch.setenv("CONVERSATION_TTL_SECONDS", "3600")
    assert app_mod.ConversationStore().ttl == 3600
    monkeypatch.setenv("CONVERSATION_TTL_SECONDS", "30")  # below the 60 floor
    with pytest.raises(app_mod.ConfigError):
        app_mod.ConversationStore()


def test_local_store_truncates_like_redis(local_store, conversation_id):
    local_store.append("tenant-a", conversation_id, "x" * 40000, "y")
    assert len(local_store.get("tenant-a", conversation_id)[0]["content"]) == 32000


# ------------------------------------------------------------- redis store get
def test_redis_get_missing_and_empty_value(redis_store, fake_redis, conversation_id):
    assert redis_store.get("tenant-a", conversation_id) == []
    key = redis_store._key("tenant-a", "default", conversation_id)
    fake_redis.data[key] = ""
    assert redis_store.get("tenant-a", conversation_id) == []


@pytest.mark.parametrize(
    "raw",
    ["not-json{", '{"role": "user", "content": "x"}', "null", "42", '"just a string"'],
)
def test_redis_get_corrupt_or_non_list_value_starts_fresh(redis_store, fake_redis, conversation_id, raw):
    key = redis_store._key("tenant-a", "default", conversation_id)
    fake_redis.data[key] = raw
    assert redis_store.get("tenant-a", conversation_id) == []


def test_redis_get_non_string_raw_type_error_starts_fresh(redis_store, fake_redis, conversation_id):
    key = redis_store._key("tenant-a", "default", conversation_id)
    fake_redis.data[key] = 12345  # json.loads(int) raises TypeError, caught
    assert redis_store.get("tenant-a", conversation_id) == []


def test_redis_get_normalizes_legacy_and_trims(redis_store, fake_redis, conversation_id):
    key = redis_store._key("tenant-a", "default", conversation_id)
    stored = (
        [{"role": "system", "content": "drop"}, "junk"]
        + [{"role": "user", "content": f"u{i}"} for i in range(5)]
        + [{"role": "assistant", "content": "a-last"}]
    )
    fake_redis.data[key] = json.dumps(stored)
    # max_turns=3 -> last 6 normalized items.
    assert contents(redis_store.get("tenant-a", conversation_id)) == [
        ("user", "u0"),
        ("user", "u1"),
        ("user", "u2"),
        ("user", "u3"),
        ("user", "u4"),
        ("assistant", "a-last"),
    ]


def test_redis_get_accepts_bytes_json(redis_store, fake_redis, conversation_id):
    key = redis_store._key("tenant-a", "default", conversation_id)
    fake_redis.data[key] = json.dumps(pair("u", "a")).encode()
    assert redis_store.get("tenant-a", conversation_id) == pair("u", "a")


def test_redis_get_error_is_dependency_error(app_mod, redis_store, fake_redis, conversation_id):
    boom = redis.RedisError("down")
    fake_redis.fail_next("get", boom)
    with pytest.raises(app_mod.DependencyError, match="conversation store unavailable") as caught:
        redis_store.get("tenant-a", conversation_id)
    assert caught.value.__cause__ is boom


def test_redis_key_is_exact_hash(redis_store, conversation_id):
    parts = f"8:tenant-a5:alice{len(conversation_id)}:{conversation_id}"
    digest = hashlib.sha256(parts.encode()).hexdigest()
    assert redis_store._key("tenant-a", "alice", conversation_id) == f"agent:conversation:{digest}"


# ---------------------------------------------------------- redis store append
def test_redis_append_stores_exact_json_with_ttl(redis_store, fake_redis, conversation_id):
    redis_store.ttl = 1234
    redis_store.append("tenant-a", conversation_id, "hello", "hi", subject="alice")
    key = redis_store._key("tenant-a", "alice", conversation_id)
    assert list(fake_redis.data) == [key]
    assert json.loads(fake_redis.data[key]) == pair("hello", "hi")
    assert fake_redis.expiries[key] == 1234
    assert ("pipe_set", key, fake_redis.data[key], 1234) in fake_redis.calls


def test_redis_append_merges_normalizes_and_trims(redis_store, fake_redis, conversation_id, monkeypatch):
    monkeypatch.setenv("MAX_HISTORY_CHARS", "64000")
    key = redis_store._key("tenant-a", "default", conversation_id)
    fake_redis.data[key] = json.dumps(
        [{"role": "system", "content": "drop"}] + [{"role": "user", "content": f"u{i}"} for i in range(6)]
    )
    redis_store.append("tenant-a", conversation_id, "new u", "new a")
    stored = json.loads(fake_redis.data[key])
    assert contents(stored) == [
        ("user", "u2"),
        ("user", "u3"),
        ("user", "u4"),
        ("user", "u5"),
        ("user", "new u"),
        ("assistant", "new a"),
    ]
    assert all(item["type"] == "text" for item in stored)


def test_redis_append_replace_skips_read_and_overwrites_corrupt(redis_store, fake_redis, conversation_id):
    key = redis_store._key("tenant-a", "default", conversation_id)
    fake_redis.data[key] = "not-json{"
    fake_redis.fail_next("pipe_get", redis.RedisError("must not be read"))
    redis_store.append("tenant-a", conversation_id, "fresh u", "fresh a", replace=True)
    assert json.loads(fake_redis.data[key]) == pair("fresh u", "fresh a")
    assert fake_redis.call_count("pipe_get") == 0


@pytest.mark.parametrize("bad_id", [None, ""])
def test_redis_append_no_id_never_touches_redis(redis_store, fake_redis, bad_id):
    redis_store.append("tenant-a", bad_id, "u", "a")
    redis_store.clear("tenant-a", bad_id)
    assert redis_store.get("tenant-a", bad_id) == []
    assert fake_redis.calls == []


def test_redis_append_watch_retry_rereads_concurrent_write(redis_store, fake_redis, conversation_id):
    redis_store.append("tenant-a", conversation_id, "u0", "a0")
    key = redis_store._key("tenant-a", "default", conversation_id)
    fake_redis.calls.clear()

    def concurrent_write():
        history = json.loads(fake_redis.data[key]) + pair("other u", "other a")
        fake_redis.data[key] = json.dumps(history)

    fake_redis.fail_next("execute", redis.WatchError("changed"))
    fake_redis.execute_failure_hooks.append(concurrent_write)
    redis_store.append("tenant-a", conversation_id, "my u", "my a")

    assert fake_redis.call_count("watch") == 2
    assert fake_redis.call_count("execute") == 2
    assert contents(json.loads(fake_redis.data[key])) == [
        ("user", "u0"),
        ("assistant", "a0"),
        ("user", "other u"),
        ("assistant", "other a"),
        ("user", "my u"),
        ("assistant", "my a"),
    ]


def test_redis_append_watch_error_on_watch_then_succeeds(redis_store, fake_redis, conversation_id):
    fake_redis.fail_next("watch", redis.WatchError("changed"))
    redis_store.append("tenant-a", conversation_id, "u", "a")
    assert fake_redis.call_count("watch") == 2
    assert redis_store.get("tenant-a", conversation_id) == pair("u", "a")


def test_redis_append_persistent_contention_after_three_tries(app_mod, redis_store, fake_redis, conversation_id):
    redis_store.append("tenant-a", conversation_id, "u0", "a0")
    key = redis_store._key("tenant-a", "default", conversation_id)
    before = fake_redis.data[key]
    fake_redis.calls.clear()
    fake_redis.fail_next("execute", redis.WatchError("changed"), times=3)
    with pytest.raises(app_mod.DependencyError, match="conversation store contention"):
        redis_store.append("tenant-a", conversation_id, "u1", "a1")
    assert fake_redis.call_count("watch") == 3
    assert fake_redis.call_count("execute") == 3
    assert fake_redis.data[key] == before  # nothing was written


@pytest.mark.parametrize("command", ["pipeline", "watch", "pipe_get", "multi", "pipe_set", "execute"])
def test_redis_append_redis_error_is_dependency_error(app_mod, redis_store, fake_redis, conversation_id, command):
    boom = redis.RedisError("down")
    fake_redis.fail_next(command, boom)
    with pytest.raises(app_mod.DependencyError, match="conversation store unavailable") as caught:
        redis_store.append("tenant-a", conversation_id, "u", "a")
    assert caught.value.__cause__ is boom


def test_redis_append_corrupt_existing_starts_fresh(redis_store, fake_redis, conversation_id):
    key = redis_store._key("tenant-a", "default", conversation_id)
    fake_redis.data[key] = "not-json{"
    redis_store.append("tenant-a", conversation_id, "u", "a")
    assert redis_store.get("tenant-a", conversation_id) == pair("u", "a")


# ----------------------------------------------------------- redis store clear
def test_redis_clear_deletes_only_target_key(redis_store, fake_redis, conversation_id):
    redis_store.append("tenant-a", conversation_id, "u", "a", subject="alice")
    redis_store.append("tenant-a", conversation_id, "u", "a", subject="bob")
    redis_store.clear("tenant-a", conversation_id, subject="alice")
    redis_store.clear("tenant-a", "never-existed")
    assert list(fake_redis.data) == [redis_store._key("tenant-a", "bob", conversation_id)]
    assert redis_store.get("tenant-a", conversation_id, subject="alice") == []


def test_redis_clear_error_is_dependency_error(app_mod, redis_store, fake_redis, conversation_id):
    boom = redis.RedisError("down")
    fake_redis.fail_next("delete", boom)
    with pytest.raises(app_mod.DependencyError, match="conversation store unavailable") as caught:
        redis_store.clear("tenant-a", conversation_id)
    assert caught.value.__cause__ is boom


# ------------------------------------------------------------ _redis_client
@pytest.fixture
def redis_cache_guard(app_mod):
    saved = dict(app_mod._redis_cache)
    app_mod._redis_cache.clear()
    yield
    app_mod._redis_cache.clear()
    app_mod._redis_cache.update(saved)


def test_redis_client_none_without_url(app_mod, monkeypatch, redis_cache_guard):
    monkeypatch.delenv("REDIS_URL", raising=False)
    assert app_mod._redis_client() is None
    assert app_mod._redis_cache == {}


def test_redis_client_caches_per_url_with_timeouts(app_mod, monkeypatch, redis_cache_guard):
    calls = []

    def fake_from_url(url, **kwargs):
        calls.append((url, kwargs))
        return SimpleNamespace(url=url)

    monkeypatch.setattr(app_mod.redis.Redis, "from_url", staticmethod(fake_from_url))
    monkeypatch.setenv("REDIS_URL", "redis://one:6379/0")
    first = app_mod._redis_client()
    assert app_mod._redis_client() is first
    assert calls == [
        (
            "redis://one:6379/0",
            {"decode_responses": True, "socket_connect_timeout": 2, "socket_timeout": 2, "health_check_interval": 30},
        )
    ]
    monkeypatch.setenv("REDIS_URL", "rediss://two:6380/0")
    second = app_mod._redis_client()
    assert second is not first and second.url == "rediss://two:6380/0"
    # Single-entry cache: switching back rebuilds rather than reusing `first`.
    monkeypatch.setenv("REDIS_URL", "redis://one:6379/0")
    third = app_mod._redis_client()
    assert third is not first and len(calls) == 3


# --------------------------------------------------------- local rate limiter
@pytest.fixture
def local_limiter(app_mod, monkeypatch):
    monkeypatch.setattr(app_mod, "_redis_client", lambda: None)
    return app_mod.RateLimiter(limit=2)


def test_local_limiter_allow_peek_record_counts(local_limiter, clock):
    assert local_limiter.peek_exceeded("tenant-a") is False
    assert local_limiter._local == {}  # peek creates no entry
    assert local_limiter.allow("tenant-a") == (True, 30)
    assert local_limiter.peek_exceeded("tenant-a") is False
    local_limiter.record("tenant-a")
    assert local_limiter.peek_exceeded("tenant-a") is True
    # Over-limit requests are still recorded (fixed window keeps counting).
    assert local_limiter.allow("tenant-a") == (False, 30)
    assert local_limiter._count("tenant-a", record=False) == 3
    # Other keys are independent.
    assert local_limiter.allow("tenant-b") == (True, 30)


@pytest.mark.parametrize("offset,retry", [(0, 60), (1, 59), (30, 30), (59, 1), (59.9, 1)])
def test_local_limiter_retry_after_edges(local_limiter, clock, offset, retry):
    clock.now = 60 * 20000 + offset
    assert local_limiter.allow(f"key-{offset}") == (True, retry)


def test_local_limiter_window_rollover_resets(local_limiter, clock):
    assert local_limiter.allow("tenant-a")[0] is True
    assert local_limiter.allow("tenant-a")[0] is True
    assert local_limiter.allow("tenant-a")[0] is False
    clock.now += 31  # into the next fixed window
    assert local_limiter.peek_exceeded("tenant-a") is False
    assert local_limiter._count("tenant-a", record=False) == 0
    assert local_limiter.allow("tenant-a")[0] is True
    assert local_limiter._count("tenant-a", record=False) == 1


def test_local_limiter_prunes_stale_windows_over_10000(local_limiter, clock):
    window = int(clock.now // 60)
    for i in range(10000):
        local_limiter._local[f"stale-{i}"] = (window - 1, 5)
    local_limiter._local["current"] = (window, 1)
    assert len(local_limiter._local) == 10001
    # Any count call triggers the prune; peek must not add its own entry.
    assert local_limiter._count("brand-new", record=False) == 0
    assert local_limiter._local == {"current": (window, 1)}


def test_local_limiter_no_prune_at_exactly_10000(local_limiter, clock):
    window = int(clock.now // 60)
    for i in range(10000):
        local_limiter._local[f"stale-{i}"] = (window - 1, 5)
    assert local_limiter._count("brand-new", record=False) == 0
    assert len(local_limiter._local) == 10000


def test_rate_limiter_limit_from_env_and_explicit(app_mod, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_REQUESTS_PER_MINUTE", "7")
    assert app_mod.RateLimiter().limit == 7
    assert app_mod.RateLimiter(limit=3).limit == 3  # explicit wins over env
    monkeypatch.setenv("CUSTOM_LIMIT", "9")
    assert app_mod.RateLimiter(env_name="CUSTOM_LIMIT").limit == 9
    monkeypatch.setenv("RATE_LIMIT_REQUESTS_PER_MINUTE", "0")  # below floor
    with pytest.raises(app_mod.ConfigError):
        app_mod.RateLimiter()
    assert app_mod.RateLimiter(limit=1).limit == 1  # explicit skips env parse


# --------------------------------------------------------- redis rate limiter
@pytest.fixture
def redis_limiter(app_mod, fake_redis):
    return app_mod.RateLimiter(limit=2)


def rate_key(key, clock):
    window = int(clock.now // 60)
    return f"agent:rate:{hashlib.sha256(key.encode()).hexdigest()}:{window}"


def test_redis_limiter_counts_stored_value_and_expiry(redis_limiter, fake_redis, clock):
    key = rate_key("tenant-a", clock)
    assert redis_limiter.peek_exceeded("tenant-a") is False
    assert fake_redis.data == {}  # peek writes nothing
    assert redis_limiter.allow("tenant-a") == (True, 30)
    assert fake_redis.data == {key: "1"}
    assert fake_redis.expiries == {key: 61}
    redis_limiter.record("tenant-a")
    assert fake_redis.data[key] == "2"
    assert redis_limiter.peek_exceeded("tenant-a") is True
    assert redis_limiter.allow("tenant-a") == (False, 30)
    assert fake_redis.data[key] == "3"
    # Raw key never appears in Redis keys.
    assert "tenant-a" not in key


def test_redis_limiter_peek_does_not_incr_or_expire(redis_limiter, fake_redis, clock):
    redis_limiter.allow("tenant-a")
    fake_redis.calls.clear()
    assert redis_limiter.peek_exceeded("tenant-a") is False
    assert fake_redis.calls == [("get", rate_key("tenant-a", clock))]


def test_redis_limiter_window_rollover_uses_new_key(redis_limiter, fake_redis, clock):
    old_key = rate_key("tenant-a", clock)
    redis_limiter.allow("tenant-a")
    redis_limiter.allow("tenant-a")
    assert redis_limiter.allow("tenant-a")[0] is False
    clock.now += 31
    new_key = rate_key("tenant-a", clock)
    assert new_key != old_key
    assert redis_limiter.peek_exceeded("tenant-a") is False
    assert redis_limiter.allow("tenant-a")[0] is True
    assert fake_redis.data[new_key] == "1"
    assert fake_redis.data[old_key] == "3"  # old window left to expire


def test_redis_limiter_per_key_isolation(redis_limiter, fake_redis, clock):
    redis_limiter.record("tenant-a")
    redis_limiter.record("tenant-a")
    assert redis_limiter.peek_exceeded("tenant-a") is True
    assert redis_limiter.peek_exceeded("tenant-b") is False
    assert set(fake_redis.data) == {rate_key("tenant-a", clock)}


@pytest.mark.parametrize("command", ["pipeline", "pipe_incr", "pipe_expire", "execute"])
def test_redis_limiter_record_error_is_dependency_error(app_mod, redis_limiter, fake_redis, command):
    boom = redis.RedisError("down")
    fake_redis.fail_next(command, boom)
    with pytest.raises(app_mod.DependencyError, match="rate limiter unavailable") as caught:
        redis_limiter.allow("tenant-a")
    assert caught.value.__cause__ is boom


def test_redis_limiter_peek_error_is_dependency_error(app_mod, redis_limiter, fake_redis):
    boom = redis.RedisError("down")
    fake_redis.fail_next("get", boom)
    with pytest.raises(app_mod.DependencyError, match="rate limiter unavailable") as caught:
        redis_limiter.peek_exceeded("tenant-a")
    assert caught.value.__cause__ is boom


def test_redis_limiter_corrupt_counter_is_dependency_error(app_mod, redis_limiter, fake_redis, clock):
    fake_redis.data[rate_key("tenant-a", clock)] = "not-a-number"
    with pytest.raises(app_mod.DependencyError):
        redis_limiter.peek_exceeded("tenant-a")
