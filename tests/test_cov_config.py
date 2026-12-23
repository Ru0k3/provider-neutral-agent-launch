"""Config / auth-env helper coverage: env parsers, provider/model selection,
API-key parsing, BASE_URL validation, validate_config, Redis client cache.

All deterministic: env is monkeypatched, Redis construction is faked, and no
network call is ever made. A few tests at the bottom of the BASE_URL and
Redis sections assert the *intended* contract and currently fail, exposing
real bugs for the coordinator to fix in app.py (noted inline).
"""

import hashlib
import json

import pytest

# Vars conftest does not clear but validate_config / _model read. A developer
# shell exporting e.g. GEMINI_MODEL must not leak into these tests.
EXTRA_ENV_VARS = [
    "GEMINI_MODEL",
    "CLAUDE_MODEL",
    "OLLAMA_MODEL",
    "OPENAI_COMPATIBLE_MODEL",
    "MAX_CONCURRENCY",
    "TOTAL_DEADLINE_SECONDS",
    "MAX_HISTORY_CHARS",
    "X_BOOL",
    "X_INT",
    "X_FLOAT",
    "X_REQUIRED",
]


@pytest.fixture(autouse=True)
def clean_extra_env_and_redis_cache(app_mod, monkeypatch):
    for name in EXTRA_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    saved_cache = dict(app_mod._redis_cache)
    app_mod._redis_cache.clear()
    yield
    app_mod._redis_cache.clear()
    app_mod._redis_cache.update(saved_cache)


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()


# ------------------------------------------------------------ ProviderRateLimit
@pytest.mark.parametrize(
    "given,expected",
    [(None, 1), (1, 1), (30, 30), (300, 300), (301, 300), (99999, 300), (0, 1), (-5, 1), (2.9, 2), ("10", 10)],
)
def test_provider_rate_limit_clamps_retry_after(app_mod, given, expected):
    exc = app_mod.ProviderRateLimit() if given is None else app_mod.ProviderRateLimit(given)
    assert exc.retry_after == expected
    assert str(exc) == "provider rate limited"
    assert isinstance(exc, app_mod.ProviderError)


@pytest.mark.parametrize("given,error", [(None, TypeError), ("soon", ValueError)])
def test_provider_rate_limit_rejects_non_numeric(app_mod, given, error):
    with pytest.raises(error):
        app_mod.ProviderRateLimit(given)


# ------------------------------------------------------------------- _env_bool
@pytest.mark.parametrize("default", [True, False])
def test_env_bool_unset_returns_default(app_mod, default):
    assert app_mod._env_bool("X_BOOL", default) is default
    assert app_mod._env_bool("X_BOOL") is False


@pytest.mark.parametrize("raw", ["1", "true", "TRUE", " True ", "yes", "YES", "on", "On"])
def test_env_bool_true_spellings(app_mod, monkeypatch, raw):
    monkeypatch.setenv("X_BOOL", raw)
    assert app_mod._env_bool("X_BOOL") is True


@pytest.mark.parametrize("raw", ["0", "false", "FALSE", " no ", "off", "OFF", "", " "])
def test_env_bool_false_spellings_override_true_default(app_mod, monkeypatch, raw):
    # Even an explicitly empty/blank value is False, not "use the default".
    monkeypatch.setenv("X_BOOL", raw)
    assert app_mod._env_bool("X_BOOL", True) is False


@pytest.mark.parametrize("raw", ["2", "y", "t", "enabled", "truee", "-1"])
def test_env_bool_invalid_raises_config_error(app_mod, monkeypatch, raw):
    monkeypatch.setenv("X_BOOL", raw)
    with pytest.raises(app_mod.ConfigError, match="X_BOOL must be a boolean"):
        app_mod._env_bool("X_BOOL")


# -------------------------------------------------------------------- _env_int
def test_env_int_unset_returns_default(app_mod):
    assert app_mod._env_int("X_INT", 512, 1, 32768) == 512


@pytest.mark.parametrize("raw,expected", [("1", 1), ("32768", 32768), (" 42 ", 42), ("+7", 7)])
def test_env_int_valid_and_boundaries(app_mod, monkeypatch, raw, expected):
    monkeypatch.setenv("X_INT", raw)
    assert app_mod._env_int("X_INT", 512, 1, 32768) == expected


@pytest.mark.parametrize("raw", ["0", "-1", "32769", "999999999999999999999"])
def test_env_int_out_of_range(app_mod, monkeypatch, raw):
    monkeypatch.setenv("X_INT", raw)
    with pytest.raises(app_mod.ConfigError, match=r"X_INT must be between 1 and 32768"):
        app_mod._env_int("X_INT", 512, 1, 32768)


@pytest.mark.parametrize("raw", ["", "abc", "5.0", "0x10", "1e3", "5 tokens"])
def test_env_int_malformed(app_mod, monkeypatch, raw):
    monkeypatch.setenv("X_INT", raw)
    with pytest.raises(app_mod.ConfigError, match="X_INT must be an integer"):
        app_mod._env_int("X_INT", 512, 1, 32768)


def test_max_tokens_uses_env_int_bounds(app_mod, monkeypatch):
    assert app_mod._max_tokens() == 512
    monkeypatch.setenv("MAX_TOKENS", "32768")
    assert app_mod._max_tokens() == 32768
    monkeypatch.setenv("MAX_TOKENS", "32769")
    with pytest.raises(app_mod.ConfigError, match="MAX_TOKENS must be between"):
        app_mod._max_tokens()


# ------------------------------------------------------------------ _env_float
def test_env_float_unset_returns_default(app_mod):
    assert app_mod._env_float("X_FLOAT", 60.0, 1.0, 600.0) == 60.0


@pytest.mark.parametrize(
    "raw,expected",
    [("1", 1.0), ("1.0", 1.0), ("600", 600.0), (" 2.5 ", 2.5), ("1e2", 100.0), ("+3.5", 3.5)],
)
def test_env_float_valid_and_boundaries(app_mod, monkeypatch, raw, expected):
    monkeypatch.setenv("X_FLOAT", raw)
    assert app_mod._env_float("X_FLOAT", 60.0, 1.0, 600.0) == expected


@pytest.mark.parametrize("raw", ["0.99", "600.01", "-1", "inf", "-inf", "nan", "1e999"])
def test_env_float_out_of_range_including_non_finite(app_mod, monkeypatch, raw):
    # nan/inf parse as floats but must not slip past the range check.
    monkeypatch.setenv("X_FLOAT", raw)
    with pytest.raises(app_mod.ConfigError, match=r"X_FLOAT must be between 1\.0 and 600\.0"):
        app_mod._env_float("X_FLOAT", 60.0, 1.0, 600.0)


@pytest.mark.parametrize("raw", ["", "abc", "1,5", "60s", "0x10"])
def test_env_float_malformed(app_mod, monkeypatch, raw):
    monkeypatch.setenv("X_FLOAT", raw)
    with pytest.raises(app_mod.ConfigError, match="X_FLOAT must be a number"):
        app_mod._env_float("X_FLOAT", 60.0, 1.0, 600.0)


# ------------------------------------------------------------------- _provider
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("mock", "mock"),
        ("MOCK", "mock"),
        (" Gemini ", "gemini"),
        ("claude", "claude"),
        ("ollama", "ollama"),
        ("openai_compatible", "openai_compatible"),
    ],
)
def test_provider_normalizes_case_and_whitespace(app_mod, monkeypatch, raw, expected):
    monkeypatch.setenv("PROVIDER", raw)
    assert app_mod._provider() == expected


def test_provider_defaults_to_mock_when_unset(app_mod, monkeypatch):
    monkeypatch.delenv("PROVIDER", raising=False)
    assert app_mod._provider() == "mock"


@pytest.mark.parametrize("raw", ["", "   ", "gpt", "openai", "gemini2", "mock,gemini"])
def test_provider_unsupported_raises_value_error(app_mod, monkeypatch, raw):
    monkeypatch.setenv("PROVIDER", raw)
    with pytest.raises(ValueError, match="Unsupported PROVIDER"):
        app_mod._provider()


# ---------------------------------------------------------------------- _model
@pytest.mark.parametrize(
    "provider,expected",
    [
        ("mock", "mock"),
        ("gemini", "gemini-3.8-flash"),
        ("claude", "claude-sonnet-5-6"),
        ("ollama", "gemma4:e4b"),
        ("openai_compatible", "local-model"),
    ],
)
def test_model_defaults_per_provider(app_mod, provider, expected):
    assert app_mod._model(provider) == expected


def test_model_provider_specific_env_beats_generic(app_mod, monkeypatch):
    monkeypatch.setenv("MODEL", "generic-model")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-custom")
    assert app_mod._model("gemini") == "gemini-custom"
    # A provider with no specific var set still falls back to generic MODEL.
    assert app_mod._model("claude") == "generic-model"
    # Mock has no provider-specific var, so generic MODEL applies to it too.
    assert app_mod._model("mock") == "generic-model"


def test_model_empty_env_values_fall_through(app_mod, monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "")
    monkeypatch.setenv("MODEL", "generic-model")
    assert app_mod._model("gemini") == "generic-model"
    monkeypatch.setenv("MODEL", "")
    assert app_mod._model("gemini") == "gemini-3.8-flash"


def test_model_exactly_200_chars_is_valid(app_mod, monkeypatch):
    monkeypatch.setenv("MODEL", "m" * 200)
    assert app_mod._model("mock") == "m" * 200


@pytest.mark.parametrize("raw", ["m" * 201, "bad\nmodel", "bad\tmodel", "bad\rmodel", "bad\x1fmodel"])
def test_model_too_long_or_control_chars_invalid(app_mod, monkeypatch, raw):
    monkeypatch.setenv("MODEL", raw)
    with pytest.raises(app_mod.ConfigError, match="model name is invalid"):
        app_mod._model("mock")


def test_model_invalid_provider_specific_value_not_masked_by_generic(app_mod, monkeypatch):
    monkeypatch.setenv("MODEL", "fine-model")
    monkeypatch.setenv("CLAUDE_MODEL", "bad\nmodel")
    with pytest.raises(app_mod.ConfigError, match="model name is invalid"):
        app_mod._model("claude")


# ---------------------------------------------------------------- _require_env
def test_require_env_returns_value_verbatim(app_mod, monkeypatch):
    monkeypatch.setenv("X_REQUIRED", "some-value")
    assert app_mod._require_env("X_REQUIRED") == "some-value"


@pytest.mark.parametrize("setup", ["unset", "empty"])
def test_require_env_missing_or_empty_raises(app_mod, monkeypatch, setup):
    if setup == "empty":
        monkeypatch.setenv("X_REQUIRED", "")
    with pytest.raises(app_mod.ConfigError, match="X_REQUIRED is not configured"):
        app_mod._require_env("X_REQUIRED")


# ------------------------------------------------------------------- _api_keys
@pytest.mark.parametrize("raw", [None, "", "   ", "{}"])
def test_api_keys_unset_blank_or_empty_object(app_mod, monkeypatch, raw):
    if raw is not None:
        monkeypatch.setenv("AGENT_API_KEYS", raw)
    assert app_mod._api_keys() == {}


def test_api_keys_valid_normalizes_prefix_and_case(app_mod, monkeypatch):
    a, b = digest("key-a"), digest("key-b")
    monkeypatch.setenv("AGENT_API_KEYS", json.dumps({"tenant-a": f"sha256:{a.upper()}", "tenant_b.1-x": b}))
    assert app_mod._api_keys() == {"tenant-a": a, "tenant_b.1-x": b}


def test_api_keys_tenant_id_max_length_valid(app_mod, monkeypatch):
    tenant = "t" * 64
    monkeypatch.setenv("AGENT_API_KEYS", json.dumps({tenant: digest("k")}))
    assert app_mod._api_keys() == {tenant: digest("k")}


@pytest.mark.parametrize("raw", ["{", '{"a": }', '{"a": 1,}', "not json", "{'a': 'b'}"])
def test_api_keys_malformed_json(app_mod, monkeypatch, raw):
    monkeypatch.setenv("AGENT_API_KEYS", raw)
    with pytest.raises(app_mod.ConfigError, match="AGENT_API_KEYS must be a JSON object"):
        app_mod._api_keys()


@pytest.mark.parametrize("raw", ["[]", '["tenant-a"]', '"tenant-a"', "123", "null", "true"])
def test_api_keys_non_object_json(app_mod, monkeypatch, raw):
    monkeypatch.setenv("AGENT_API_KEYS", raw)
    with pytest.raises(app_mod.ConfigError, match="AGENT_API_KEYS must be a JSON object"):
        app_mod._api_keys()


@pytest.mark.parametrize(
    "tenant", ["", "t" * 65, "has space", "slash/tenant", "colon:tenant", "uniçode", "tenant!", "tenant@x"]
)
def test_api_keys_invalid_tenant_id(app_mod, monkeypatch, tenant):
    monkeypatch.setenv("AGENT_API_KEYS", json.dumps({tenant: digest("k")}))
    with pytest.raises(app_mod.ConfigError, match="invalid tenant ID"):
        app_mod._api_keys()


@pytest.mark.parametrize(
    "value",
    [
        "",
        "abc",
        "a" * 63,
        "a" * 65,
        "g" * 64,
        "sha256:" + "a" * 63,
        "SHA256:" + "a" * 64,
        "sha256:sha256:" + "a" * 64,
        123,
        None,
        True,
        ["a" * 64],
    ],
)
def test_api_keys_invalid_digest(app_mod, monkeypatch, value):
    monkeypatch.setenv("AGENT_API_KEYS", json.dumps({"tenant-a": value}))
    with pytest.raises(app_mod.ConfigError, match="values must be SHA-256 hex hashes"):
        app_mod._api_keys()


def test_api_keys_duplicate_hash_across_tenants_rejected(app_mod, monkeypatch):
    # Same hash via prefix/case variants is still a duplicate: two tenants
    # sharing one key would break tenant isolation.
    a = digest("shared-key")
    monkeypatch.setenv("AGENT_API_KEYS", json.dumps({"tenant-a": a, "tenant-b": f"sha256:{a.upper()}"}))
    with pytest.raises(app_mod.ConfigError, match="duplicate key hash"):
        app_mod._api_keys()


# -------------------------------------------------------------- validate_base_url
@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://api.example.com/v1", "https://api.example.com/v1"),
        ("https://api.example.com/v1/", "https://api.example.com/v1"),
        ("https://api.example.com///", "https://api.example.com"),
        ("HTTPS://API.EXAMPLE.COM/v1", "HTTPS://API.EXAMPLE.COM/v1"),
        ("https://api.example.com:8443/v1", "https://api.example.com:8443/v1"),
        ("https://8.8.8.8/v1", "https://8.8.8.8/v1"),
        ("http://localhost:11434", "http://localhost:11434"),
        ("http://127.0.0.1:11434", "http://127.0.0.1:11434"),
        ("http://127.5.0.9:11434", "http://127.5.0.9:11434"),
        ("http://[::1]:11434", "http://[::1]:11434"),
        ("http://ollama:11434", "http://ollama:11434"),
        ("http://host.docker.internal:11434", "http://host.docker.internal:11434"),
    ],
)
def test_validate_base_url_accepts(app_mod, url, expected):
    assert app_mod.validate_base_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "",
        "not-a-url",
        "api.example.com/v1",
        "ftp://api.example.com",
        "ws://api.example.com",
        "https://",
        "https:///v1",
        "//api.example.com/v1",
        "https://user:pass@api.example.com/v1",
        "https://user@api.example.com/v1",
        "https://:pass@api.example.com/v1",
        "https://api.example.com/v1#frag",
    ],
)
def test_validate_base_url_structurally_invalid(app_mod, url):
    with pytest.raises(app_mod.ConfigError, match="BASE_URL is invalid"):
        app_mod.validate_base_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://metadata.google.internal/computeMetadata/v1",
        "http://metadata.google.internal/",
        "https://metadata/",
        "http://metadata/",
        "https://instance-data/latest/meta-data",
    ],
)
def test_validate_base_url_metadata_hosts_blocked(app_mod, url):
    with pytest.raises(app_mod.ConfigError, match="must not point at a metadata endpoint"):
        app_mod.validate_base_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://169.254.169.254/latest/meta-data",  # cloud metadata, link-local
        "http://169.254.169.254/",
        "https://169.254.1.1/",
        "https://[fe80::1]/",
        "https://100.100.100.200/",  # Alibaba metadata
        "https://[fd00:ec2::254]/",  # AWS IPv6 metadata
        "https://0.0.0.0/",
        "https://[::]/",
        "https://224.0.0.1/",  # multicast
        "https://[ff02::1]/",
    ],
)
def test_validate_base_url_metadata_and_link_local_ips_blocked(app_mod, url):
    with pytest.raises(app_mod.ConfigError, match=r"metadata/link-local"):
        app_mod.validate_base_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.com/v1",
        "http://8.8.8.8/v1",
        "http://192.168.1.10:11434",
        "http://10.0.0.5:11434",
        "http://sub.localhost.evil.com/",
        "http://localhost.evil.com/",
    ],
)
def test_validate_base_url_http_requires_loopback_or_compose(app_mod, url):
    with pytest.raises(app_mod.ConfigError, match="must use https except for loopback/compose"):
        app_mod.validate_base_url(url)


# BUG (app.py validate_base_url): the compose check `"." not in host` treats
# every IPv6 literal as a single-label compose name, so plain http to a
# public/private IPv6 address is allowed, bypassing the https requirement.
@pytest.mark.parametrize("url", ["http://[2606:4700:4700::1111]/v1", "http://[fd00::1]/v1", "http://[2001:db8::1]/v1"])
def test_validate_base_url_http_public_ipv6_must_be_rejected(app_mod, url):
    with pytest.raises(app_mod.ConfigError, match="must use https"):
        app_mod.validate_base_url(url)


# BUG (app.py validate_base_url): a trailing DNS dot evades both the metadata
# hostname set and ip_address parsing, yet resolves to the same host.
@pytest.mark.parametrize(
    "url", ["https://metadata.google.internal./", "https://169.254.169.254./latest/meta-data", "https://metadata./"]
)
def test_validate_base_url_trailing_dot_metadata_must_be_rejected(app_mod, url):
    with pytest.raises(app_mod.ConfigError, match="metadata"):
        app_mod.validate_base_url(url)


# BUG (app.py validate_base_url): IPv4-mapped IPv6 forms of the metadata /
# link-local address are not unwrapped, so https to them is allowed.
@pytest.mark.parametrize("url", ["https://[::ffff:169.254.169.254]/", "https://[0:0:0:0:0:ffff:a9fe:a9fe]/"])
def test_validate_base_url_ipv4_mapped_metadata_must_be_rejected(app_mod, url):
    with pytest.raises(app_mod.ConfigError, match=r"metadata/link-local"):
        app_mod.validate_base_url(url)


# BUG (app.py validate_base_url): the port is never inspected, so a
# non-numeric or out-of-range port passes startup validation and only fails
# later, per request, instead of failing fast as ConfigError.
@pytest.mark.parametrize(
    "url", ["https://api.example.com:badport/v1", "https://api.example.com:99999/v1", "http://localhost:0x50/"]
)
def test_validate_base_url_invalid_port_must_be_rejected(app_mod, url):
    with pytest.raises(app_mod.ConfigError, match="BASE_URL is invalid"):
        app_mod.validate_base_url(url)


# -------------------------------------------------------------------- _base_url
def test_base_url_uses_default_when_env_unset(app_mod):
    assert app_mod._base_url("https://default.example.com/v1/") == "https://default.example.com/v1"


def test_base_url_env_overrides_default(app_mod, monkeypatch):
    monkeypatch.setenv("BASE_URL", "http://ollama:11434/")
    assert app_mod._base_url("https://default.example.com") == "http://ollama:11434"


def test_base_url_invalid_env_rejected_even_with_valid_default(app_mod, monkeypatch):
    monkeypatch.setenv("BASE_URL", "http://api.example.com")
    with pytest.raises(app_mod.ConfigError, match="must use https"):
        app_mod._base_url("https://default.example.com")


def test_base_url_invalid_default_rejected_when_env_unset(app_mod):
    with pytest.raises(app_mod.ConfigError, match="BASE_URL is invalid"):
        app_mod._base_url("ftp://default.example.com")


def test_base_url_empty_env_is_invalid_not_default(app_mod, monkeypatch):
    # getenv returns "" (not the default), and "" fails validation: fail closed.
    monkeypatch.setenv("BASE_URL", "")
    with pytest.raises(app_mod.ConfigError, match="BASE_URL is invalid"):
        app_mod._base_url("https://default.example.com")


# --------------------------------------------------------------- validate_config
def test_validate_config_passes_with_defaults(app_mod):
    assert app_mod.validate_config() is None


def test_validate_config_passes_with_full_valid_config(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-custom")
    monkeypatch.setenv("REQUIRE_API_KEY", "true")
    monkeypatch.setenv("AGENT_API_KEYS", json.dumps({"tenant-a": digest("k")}))
    monkeypatch.setenv("MAX_TOKENS", "32768")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS_PER_MINUTE", "100000")
    monkeypatch.setenv("MAX_CONVERSATION_TURNS", "200")
    monkeypatch.setenv("CONVERSATION_TTL_SECONDS", "2592000")
    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", "600")
    monkeypatch.setenv("TOTAL_DEADLINE_SECONDS", "900")
    monkeypatch.setenv("MAX_CONCURRENCY", "256")
    monkeypatch.setenv("BASE_URL", "https://api.example.com/v1")
    monkeypatch.setenv("REDIS_URL", "rediss://redis.example.com:6379/0")
    assert app_mod.validate_config() is None


@pytest.mark.parametrize("redis_url", ["redis://localhost:6379/0", "rediss://cache:6380", "REDIS://localhost:6379"])
def test_validate_config_accepts_redis_schemes(app_mod, monkeypatch, redis_url):
    monkeypatch.setenv("REDIS_URL", redis_url)
    assert app_mod.validate_config() is None


@pytest.mark.parametrize(
    "name,value,match",
    [
        ("REQUIRE_API_KEY", "maybe", "REQUIRE_API_KEY must be a boolean"),
        ("AGENT_API_KEYS", "{bad", "AGENT_API_KEYS must be a JSON object"),
        ("MAX_TOKENS", "0", "MAX_TOKENS must be between 1 and 32768"),
        ("MAX_TOKENS", "many", "MAX_TOKENS must be an integer"),
        ("RATE_LIMIT_REQUESTS_PER_MINUTE", "0", "RATE_LIMIT_REQUESTS_PER_MINUTE must be between"),
        ("RATE_LIMIT_REQUESTS_PER_MINUTE", "100001", "must be between 1 and 100000"),
        ("MAX_CONVERSATION_TURNS", "201", "MAX_CONVERSATION_TURNS must be between 1 and 200"),
        ("CONVERSATION_TTL_SECONDS", "59", "CONVERSATION_TTL_SECONDS must be between 60"),
        ("REQUEST_TIMEOUT_SECONDS", "0.5", "REQUEST_TIMEOUT_SECONDS must be between"),
        ("REQUEST_TIMEOUT_SECONDS", "soon", "REQUEST_TIMEOUT_SECONDS must be a number"),
        ("TOTAL_DEADLINE_SECONDS", "4.9", "TOTAL_DEADLINE_SECONDS must be between 5.0 and 900.0"),
        ("MAX_CONCURRENCY", "257", "MAX_CONCURRENCY must be between 1 and 256"),
        ("MAX_CONCURRENCY", "0", "MAX_CONCURRENCY must be between 1 and 256"),
        ("BASE_URL", "http://api.example.com", "BASE_URL must use https"),
        ("BASE_URL", "https://169.254.169.254/", "metadata/link-local"),
        ("REDIS_URL", "http://localhost:6379", r"REDIS_URL must use redis:// or rediss://"),
        ("REDIS_URL", "localhost:6379", r"REDIS_URL must use redis:// or rediss://"),
        ("REDIS_URL", "redis", r"REDIS_URL must use redis:// or rediss://"),
        ("MODEL", "bad\nmodel", "model name is invalid"),
    ],
)
def test_validate_config_rejects_bad_values(app_mod, monkeypatch, name, value, match):
    monkeypatch.setenv(name, value)
    with pytest.raises(app_mod.ConfigError, match=match):
        app_mod.validate_config()


def test_validate_config_unsupported_provider_is_value_error(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "bogus")
    with pytest.raises(ValueError, match="Unsupported PROVIDER: bogus"):
        app_mod.validate_config()


def test_validate_config_checks_provider_specific_model(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_MODEL", "x" * 201)
    with pytest.raises(app_mod.ConfigError, match="model name is invalid"):
        app_mod.validate_config()


def test_validate_config_empty_base_and_redis_urls_are_skipped(app_mod, monkeypatch):
    # Empty string is treated as "not configured" here (unlike _base_url,
    # which fails closed on it) -- startup must not crash on blank env vars
    # that deployment templates commonly inject.
    monkeypatch.setenv("BASE_URL", "")
    monkeypatch.setenv("REDIS_URL", "")
    assert app_mod.validate_config() is None


# ---------------------------------------------------------------- _redis_client
def test_redis_client_none_when_unset_or_empty(app_mod, monkeypatch):
    assert app_mod._redis_client() is None
    monkeypatch.setenv("REDIS_URL", "")
    assert app_mod._redis_client() is None


def test_redis_client_constructs_with_timeouts_and_caches(app_mod, monkeypatch):
    calls = []

    def fake_from_url(url, **kwargs):
        calls.append((url, kwargs))
        return object()

    monkeypatch.setattr(app_mod.redis.Redis, "from_url", staticmethod(fake_from_url))
    monkeypatch.setenv("REDIS_URL", "redis://cache:6379/0")
    first = app_mod._redis_client()
    assert first is not None
    assert app_mod._redis_client() is first  # same URL: cached, not rebuilt
    assert calls == [
        (
            "redis://cache:6379/0",
            {"decode_responses": True, "socket_connect_timeout": 2, "socket_timeout": 2, "health_check_interval": 30},
        )
    ]


def test_redis_client_rebuilds_when_url_changes(app_mod, monkeypatch):
    made = []

    def fake_from_url(url, **kwargs):
        client = object()
        made.append((url, client))
        return client

    monkeypatch.setattr(app_mod.redis.Redis, "from_url", staticmethod(fake_from_url))
    monkeypatch.setenv("REDIS_URL", "redis://one:6379/0")
    first = app_mod._redis_client()
    monkeypatch.setenv("REDIS_URL", "redis://two:6379/0")
    second = app_mod._redis_client()
    assert second is not first
    assert [url for url, _ in made] == ["redis://one:6379/0", "redis://two:6379/0"]
    # Switching back rebuilds again rather than resurrecting the old client.
    monkeypatch.setenv("REDIS_URL", "redis://one:6379/0")
    assert app_mod._redis_client() is not first


# BUG (app.py _redis_client): the cache URL is stored before from_url runs.
# If construction fails after a URL change, the stale client for the old URL
# stays cached under the new URL and is silently returned on the next call.
def test_redis_client_failed_rebuild_must_not_serve_stale_client(app_mod, monkeypatch):
    good = object()

    def flaky_from_url(url, **kwargs):
        if "two" in url:
            raise ConnectionError("cannot construct client")
        return good

    monkeypatch.setattr(app_mod.redis.Redis, "from_url", staticmethod(flaky_from_url))
    monkeypatch.setenv("REDIS_URL", "redis://one:6379/0")
    assert app_mod._redis_client() is good
    monkeypatch.setenv("REDIS_URL", "redis://two:6379/0")
    with pytest.raises(ConnectionError):
        app_mod._redis_client()
    # Retry must attempt construction again (and fail), not return `good`.
    with pytest.raises(ConnectionError):
        app_mod._redis_client()


# ------------------------------------------------------------- _normalize_history
@pytest.mark.parametrize("history", [None, {}, "text", 42, ("a",)])
def test_normalize_history_non_list_is_empty(app_mod, history):
    assert app_mod._normalize_history(history) == []


def test_validate_base_url_rejects_intranet_http_and_query_and_numeric_spellings(app_mod):
    for url in (
        "http://vault:8200/v1",
        "http://redis:6379",
        "http://my-service:8080",
        "https://api.example.com/v1?x=1",
        "https://2852039166/latest",
        "https://0177.0.0.1/",
        "https://0x7f000001/",
    ):
        with pytest.raises(app_mod.ConfigError):
            app_mod.validate_base_url(url)
    assert app_mod.validate_base_url("http://ollama:11434/api") == "http://ollama:11434/api"
