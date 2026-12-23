"""Authentication, tenant isolation, and rate limiting across every endpoint.

Auth must fail closed: a deployment that asks for API keys but has none
configured, or that selects a real provider without its key, returns 503
instead of quietly serving unauthenticated or unconfigured traffic. Mock
mode with no auth configured stays open for local development.
"""

import pytest

ENDPOINTS = [
    ("POST", "/run", {"input": "hello"}),
    ("POST", "/stream", {"input": "hello"}),
    ("GET", "/metrics", None),
    ("DELETE", "/conversations/some-id", None),
]


def call(client, method, path, payload, headers=None):
    return client.request(method, path, json=payload, headers=headers or {})


@pytest.mark.parametrize("method,path,payload", ENDPOINTS)
def test_every_endpoint_requires_key_when_auth_on(client, configure_auth, method, path, payload):
    configure_auth()
    assert call(client, method, path, payload).status_code == 401
    wrong = call(client, method, path, payload, {"X-API-Key": "wrong-key"})
    assert wrong.status_code == 401


def test_health_stays_open_when_auth_on(client, configure_auth):
    configure_auth()
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_metrics_accepts_valid_key_when_auth_on(client, configure_auth):
    keys = configure_auth()
    response = client.get("/metrics", headers={"X-API-Key": keys["tenant-a"]})
    assert response.status_code == 200
    assert "agent_requests_total" in response.text


def test_mock_mode_without_auth_is_open(client):
    assert client.post("/run", json={"input": "hello"}).status_code == 200
    assert client.get("/metrics").status_code == 200


def test_require_api_key_without_configured_keys_fails_closed(client, monkeypatch):
    monkeypatch.setenv("REQUIRE_API_KEY", "true")
    monkeypatch.delenv("AGENT_API_KEYS", raising=False)
    assert client.post("/run", json={"input": "hello"}).status_code == 503
    assert client.get("/metrics").status_code == 503


def test_require_api_key_with_empty_key_map_fails_closed(client, monkeypatch):
    monkeypatch.setenv("REQUIRE_API_KEY", "true")
    monkeypatch.setenv("AGENT_API_KEYS", "{}")
    assert client.post("/run", json={"input": "hello"}).status_code == 503


def test_malformed_agent_api_keys_fails_closed(client, monkeypatch):
    monkeypatch.setenv("REQUIRE_API_KEY", "true")
    monkeypatch.setenv("AGENT_API_KEYS", "not-json")
    response = client.post("/run", headers={"X-API-Key": "anything"}, json={"input": "hello"})
    assert response.status_code == 503


@pytest.mark.parametrize(
    "provider,missing",
    [("gemini", "GEMINI_API_KEY"), ("claude", "ANTHROPIC_API_KEY")],
)
def test_real_provider_without_its_key_fails_closed(client, monkeypatch, provider, missing):
    monkeypatch.setenv("PROVIDER", provider)
    monkeypatch.delenv(missing, raising=False)
    assert client.post("/run", json={"input": "hello"}).status_code == 503
    assert client.post("/stream", json={"input": "hello"}).status_code == 503


@pytest.mark.parametrize(
    "bad_key",
    ["", " ", "wrong", "x" * 10000, '{"tenant-a": true}'],  # non-ASCII/NUL keys cannot be sent as headers at all
)
def test_malformed_api_keys_are_401_not_500(client, configure_auth, bad_key):
    configure_auth()
    response = client.post("/run", headers={"X-API-Key": bad_key}, json={"input": "hello"})
    assert response.status_code == 401


def test_tenant_header_must_match_authenticated_key(client, configure_auth):
    keys = configure_auth()
    response = client.post(
        "/run",
        headers={"X-API-Key": keys["tenant-a"], "X-Tenant-ID": "tenant-b"},
        json={"input": "hello"},
    )
    assert response.status_code == 403


def test_cross_tenant_history_is_isolated(client, configure_auth, conversation_id):
    """Two real tenants, same conversation ID: neither sees the other's turns."""
    keys = configure_auth()
    a = {"X-API-Key": keys["tenant-a"]}
    b = {"X-API-Key": keys["tenant-b"]}
    first_a = client.post("/run", headers=a, json={"conversation_id": conversation_id, "input": "a first"})
    assert first_a.status_code == 200
    assert first_a.json()["tenant_id"] == "tenant-a"

    first_b = client.post("/run", headers=b, json={"conversation_id": conversation_id, "input": "b first"})
    assert first_b.status_code == 200
    assert first_b.json()["tenant_id"] == "tenant-b"
    assert "remembered" not in first_b.json()["output"], "tenant-b inherited tenant-a history"

    second_a = client.post("/run", headers=a, json={"conversation_id": conversation_id, "input": "a second"})
    assert "remembered 1 prior turns" in second_a.json()["output"]
    second_b = client.post("/run", headers=b, json={"conversation_id": conversation_id, "input": "b second"})
    assert "remembered 1 prior turns" in second_b.json()["output"]


def test_rate_limit_returns_numeric_retry_after(client, configure_auth, app_mod):
    keys = configure_auth()
    app_mod.rate_limiter.limit = 1
    headers = {"X-API-Key": keys["tenant-a"]}
    assert client.post("/run", headers=headers, json={"input": "one"}).status_code == 200
    response = client.post("/run", headers=headers, json={"input": "two"})
    assert response.status_code == 429
    retry_after = int(response.headers["Retry-After"])
    assert 1 <= retry_after <= 60


def test_rate_limit_is_per_tenant(client, configure_auth, app_mod):
    keys = configure_auth()
    app_mod.rate_limiter.limit = 1
    assert client.post("/run", headers={"X-API-Key": keys["tenant-a"]}, json={"input": "one"}).status_code == 200
    assert client.post("/run", headers={"X-API-Key": keys["tenant-a"]}, json={"input": "two"}).status_code == 429
    # Tenant B has its own budget and is unaffected by tenant A's limit.
    assert client.post("/run", headers={"X-API-Key": keys["tenant-b"]}, json={"input": "one"}).status_code == 200


def test_repeated_failed_auth_is_rate_limited(client, configure_auth):
    configure_auth()
    statuses = [
        client.post("/run", headers={"X-API-Key": f"wrong-{i}"}, json={"input": "hello"}).status_code for i in range(65)
    ]
    assert 429 in statuses, f"failed auth was never rate limited: {set(statuses)}"
    assert statuses[0] == 401


def test_valid_key_still_works_after_some_failed_attempts(client, configure_auth):
    keys = configure_auth()
    for i in range(3):
        client.post("/run", headers={"X-API-Key": f"wrong-{i}"}, json={"input": "hello"})
    response = client.post("/run", headers={"X-API-Key": keys["tenant-a"]}, json={"input": "hello"})
    assert response.status_code == 200
