"""Endpoint / auth / validation coverage: error mapping and edge branches.

Focus: dependency failures (503), provider failures (429/502), schema
validation rejects (422), security headers on success AND error responses,
and the stream endpoint's fixed error marker (details never reach client).
"""

import hashlib
import json
import re
import time
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException


def cid():
    return f"cov-{uuid.uuid4()}"


def stub_request(headers=None, host="203.0.113.7"):
    client = SimpleNamespace(host=host) if host is not None else None
    return SimpleNamespace(headers=headers or {}, client=client)


def raiser(exc):
    def _raise(*args, **kwargs):
        raise exc

    return _raise


class FakeSemaphore:
    def __init__(self, acquired=True):
        self.acquired = acquired
        self.acquire_calls = 0
        self.release_calls = 0

    def acquire(self, timeout=None):
        self.acquire_calls += 1
        return self.acquired

    def release(self):
        self.release_calls += 1


def assert_security_headers(response):
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"


def metric_total(text, name, **labels):
    total = 0.0
    for line in text.splitlines():
        match = re.match(rf"{re.escape(name)}(?:\{{([^}}]*)\}})?\s+([0-9.eE+-]+)$", line)
        if not match:
            continue
        sample = dict(re.findall(r'(\w+)="([^"]*)"', match.group(1) or ""))
        if all(sample.get(k) == v for k, v in labels.items()):
            total += float(match.group(2))
    return total


# ---------------------------------------------------------------- _client_ip / _subject
def test_client_ip_uses_peer_host(app_mod):
    assert app_mod._client_ip(stub_request(host="198.51.100.9")) == "198.51.100.9"


def test_client_ip_unknown_without_client(app_mod):
    assert app_mod._client_ip(stub_request(host=None)) == "unknown"


@pytest.mark.parametrize(
    "headers,expected",
    [
        ({}, "default"),
        ({"X-User-ID": ""}, "default"),
        ({"X-User-ID": "   "}, "default"),
        ({"X-User-ID": "  alice  "}, "alice"),
        ({"X-User-ID": "x" * 128}, "x" * 128),
    ],
)
def test_subject_normalization(app_mod, headers, expected):
    assert app_mod._subject(stub_request(headers)) == expected


@pytest.mark.parametrize("value", ["x" * 129, "bad\x01subject", "tab\tinside"])
def test_subject_rejects_long_or_control_chars(app_mod, value):
    with pytest.raises(HTTPException) as err:
        app_mod._subject(stub_request({"X-User-ID": value}))
    assert err.value.status_code == 422
    assert err.value.detail == "invalid X-User-ID"


def test_oversized_user_id_header_is_422_via_endpoint(client):
    response = client.post("/run", headers={"X-User-ID": "x" * 129}, json={"input": "hi"})
    assert response.status_code == 422
    assert response.json() == {"detail": "invalid X-User-ID"}
    assert_security_headers(response)


def test_max_length_user_id_header_is_accepted(client):
    response = client.post("/run", headers={"X-User-ID": "x" * 128}, json={"input": "hi"})
    assert response.status_code == 200


# ---------------------------------------------------------------- _authenticate branches
def test_authenticate_public_wrapper_returns_tenant(app_mod, monkeypatch):
    monkeypatch.setenv("DEFAULT_TENANT_ID", "demo-tenant")
    assert app_mod.authenticate(stub_request()) == "demo-tenant"


def test_authenticate_wrapper_with_valid_key(app_mod, configure_auth):
    keys = configure_auth()
    request = stub_request({"X-API-Key": keys["tenant-b"], "X-Tenant-ID": "tenant-b"})
    assert app_mod.authenticate(request) == "tenant-b"


def test_default_tenant_id_env_used_in_mock_open_mode(client, monkeypatch):
    monkeypatch.setenv("DEFAULT_TENANT_ID", "acme-local")
    response = client.post("/run", json={"input": "hi"})
    assert response.status_code == 200
    assert response.json()["tenant_id"] == "acme-local"


def test_configured_keys_enforce_auth_even_without_require_flag(client, monkeypatch):
    """Keys present + REQUIRE_API_KEY unset: /run still demands a key."""
    digest = hashlib.sha256(b"solo-secret").hexdigest()
    monkeypatch.setenv("AGENT_API_KEYS", json.dumps({"solo": digest}))
    monkeypatch.delenv("REQUIRE_API_KEY", raising=False)
    assert client.post("/run", json={"input": "hi"}).status_code == 401
    ok = client.post("/run", headers={"X-API-Key": "solo-secret"}, json={"input": "hi"})
    assert ok.status_code == 200
    assert ok.json()["tenant_id"] == "solo"


def test_invalid_require_api_key_bool_is_503_misconfigured(client, monkeypatch):
    monkeypatch.setenv("REQUIRE_API_KEY", "banana")
    response = client.post("/run", json={"input": "hi"})
    assert response.status_code == 503
    assert response.json() == {"detail": "service misconfigured"}


def test_unknown_provider_is_503_misconfigured(client, monkeypatch):
    monkeypatch.setenv("PROVIDER", "not-a-provider")
    response = client.post("/stream", json={"input": "hi"})
    assert response.status_code == 503
    assert response.json() == {"detail": "service misconfigured"}


@pytest.mark.parametrize(
    "env",
    [{"REQUIRE_API_KEY": "true"}, {"PROVIDER": "gemini"}, {"PROVIDER": "claude"}],
)
def test_auth_required_but_no_keys_configured_is_503(client, monkeypatch, env):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("AGENT_API_KEYS", raising=False)
    response = client.post("/run", json={"input": "hi"})
    assert response.status_code == 503
    assert response.json() == {"detail": "service misconfigured"}


def test_failed_auth_limiter_dependency_error_is_503(client, configure_auth, app_mod, monkeypatch):
    keys = configure_auth()
    monkeypatch.setattr(
        app_mod.failed_auth_limiter,
        "peek_exceeded",
        raiser(app_mod.DependencyError("redis down")),
    )
    response = client.post("/run", headers={"X-API-Key": keys["tenant-a"]}, json={"input": "hi"})
    assert response.status_code == 503
    assert response.json() == {"detail": "service unavailable"}


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong"}])
def test_failed_auth_record_dependency_error_is_swallowed(client, configure_auth, app_mod, monkeypatch, headers):
    """Recording a failure is best-effort: still 401, never 503/500."""
    configure_auth()
    monkeypatch.setattr(app_mod.failed_auth_limiter, "record", raiser(app_mod.DependencyError("redis down")))
    response = client.post("/run", headers=headers, json={"input": "hi"})
    assert response.status_code == 401


def test_failed_auth_budget_exhausted_is_429_even_for_valid_key(client, configure_auth, app_mod, monkeypatch):
    keys = configure_auth()
    monkeypatch.setattr(app_mod.failed_auth_limiter, "peek_exceeded", lambda key: True)
    response = client.post("/run", headers={"X-API-Key": keys["tenant-a"]}, json={"input": "hi"})
    assert response.status_code == 429
    assert response.json() == {"detail": "too many failed attempts"}
    assert response.headers["retry-after"] == "60"


def test_rate_limiter_dependency_error_is_503(client, app_mod, monkeypatch):
    monkeypatch.setattr(app_mod.rate_limiter, "allow", raiser(app_mod.DependencyError("redis down")))
    response = client.post("/run", json={"input": "hi"})
    assert response.status_code == 503
    assert response.json() == {"detail": "service unavailable"}


def test_rate_limiter_denial_maps_retry_after_exactly(client, app_mod, monkeypatch):
    monkeypatch.setattr(app_mod.rate_limiter, "allow", lambda key: (False, 7))
    response = client.post("/run", json={"input": "hi"})
    assert response.status_code == 429
    assert response.json() == {"detail": "rate limit exceeded"}
    assert response.headers["retry-after"] == "7"
    assert_security_headers(response)


def test_auth_failure_detail_bodies(client, configure_auth):
    configure_auth()
    missing = client.post("/run", json={"input": "hi"})
    assert (missing.status_code, missing.json()) == (401, {"detail": "X-API-Key is required"})
    wrong = client.post("/run", headers={"X-API-Key": "nope"}, json={"input": "hi"})
    assert (wrong.status_code, wrong.json()) == (401, {"detail": "invalid API key"})
    mismatch = client.delete(
        f"/conversations/{cid()}",
        headers={"X-API-Key": "tenant-a-secret", "X-Tenant-ID": "tenant-b"},
    )
    assert (mismatch.status_code, mismatch.json()) == (
        403,
        {"detail": "tenant does not match API key"},
    )


# ---------------------------------------------------------------- security headers / health / metrics
@pytest.mark.parametrize(
    "method,path,payload",
    [
        ("GET", "/health", None),
        ("GET", "/metrics", None),
        ("POST", "/run", {"input": "hi"}),
        ("POST", "/stream", {"input": "hi"}),
        ("DELETE", "/conversations/some-id", None),
        ("GET", "/no-such-route", None),
        ("POST", "/run", {"input": 123}),
    ],
)
def test_security_headers_on_every_response(client, method, path, payload):
    response = client.request(method, path, json=payload)
    assert_security_headers(response)


def test_health_body_and_content_type(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["content-type"].startswith("application/json")


def test_metrics_invalid_require_bool_is_503(client, monkeypatch):
    monkeypatch.setenv("REQUIRE_API_KEY", "perhaps")
    response = client.get("/metrics")
    assert response.status_code == 503
    assert response.json() == {"detail": "service misconfigured"}
    assert_security_headers(response)


def test_metrics_requires_auth_when_keys_configured_but_not_required(client, monkeypatch):
    """Fail closed like /run: keys configured means /metrics needs the key,
    even when REQUIRE_API_KEY is unset."""
    digest = hashlib.sha256(b"solo-secret").hexdigest()
    monkeypatch.setenv("AGENT_API_KEYS", json.dumps({"solo": digest}))
    monkeypatch.delenv("REQUIRE_API_KEY", raising=False)
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"X-API-Key": "solo-secret"}).status_code == 200
    assert client.post("/run", json={"input": "hi"}).status_code == 401


def test_metrics_content_type_is_prometheus_text(client):
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "text/plain" in response.headers["content-type"]
    assert "agent_requests_total" in response.text


def test_record_request_unknown_provider_and_error_label(client, app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "bogus-provider")
    app_mod._record_request("covprobe", time.perf_counter(), "error", RuntimeError("x"))
    monkeypatch.setenv("PROVIDER", "mock")  # /metrics itself fails closed on bogus provider
    text = client.get("/metrics").text
    assert metric_total(text, "agent_requests_total", endpoint="covprobe", provider="unknown", status="error") == 1
    assert (
        metric_total(text, "agent_errors_total", endpoint="covprobe", provider="unknown", error_type="RuntimeError")
        == 1
    )


def test_record_request_success_has_no_error_sample(client, app_mod):
    app_mod._record_request("covprobe-ok", time.perf_counter())
    text = client.get("/metrics").text
    assert metric_total(text, "agent_requests_total", endpoint="covprobe-ok", provider="mock", status="success") == 1
    assert metric_total(text, "agent_errors_total", endpoint="covprobe-ok") == 0
    assert metric_total(text, "agent_request_latency_seconds_count", endpoint="covprobe-ok", provider="mock") == 1


# ---------------------------------------------------------------- _check_schema / _validate_payload
@pytest.mark.parametrize(
    "schema",
    [
        {},
        {"type": "object"},
        {"type": ["string", "null"]},
        {"properties": {"a": {"type": "string"}}},  # no declared type at this level
        {"type": "object", "properties": {"a": {"type": "array", "items": {"type": "integer"}}}},
        {"type": "object", "additionalProperties": False},
        {"anyOf": [{"type": "string"}, {"type": "number"}]},
        {"allOf": [{"type": "object"}], "not": {"type": "null"}},
        {"$defs": {"x": {"type": "boolean"}}, "definitions": {"y": {"type": "string"}}},
        {"type": "array", "prefixItems": [{"type": "string"}], "contains": {"type": "number"}},
        True,
        False,
    ],
)
def test_check_schema_accepts_valid_shapes(app_mod, schema):
    assert app_mod._check_schema(schema) is True


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "bogus"},
        {"type": []},
        {"type": ["string", "bogus"]},
        {"type": 42},
        {"type": "object", "properties": {"a": {"type": "bogus"}}},
        {"patternProperties": {"^x": {"type": "bogus"}}},
        {"$defs": {"x": {"type": "bogus"}}},
        {"definitions": {"x": {"type": "bogus"}}},
        {"type": "array", "items": {"type": "bogus"}},
        {"type": "object", "additionalProperties": {"type": "bogus"}},
        {"contains": {"type": "bogus"}},
        {"not": {"type": "bogus"}},
        {"anyOf": [{"type": "string"}, {"type": "bogus"}]},
        {"oneOf": [{"type": "bogus"}]},
        {"allOf": [{"type": "bogus"}]},
        {"prefixItems": [{"type": "bogus"}]},
        {"anyOf": ["not-a-schema"]},
        "not-a-dict",
        42,
        None,
    ],
)
def test_check_schema_rejects_invalid_shapes(app_mod, schema):
    assert app_mod._check_schema(schema) is False


def test_check_schema_depth_bound(app_mod):
    schema = {"type": "string"}
    for _ in range(20):
        schema = {"type": "array", "items": schema}
    assert app_mod._check_schema(schema) is False
    shallow = {"type": "array", "items": {"type": "array", "items": {"type": "string"}}}
    assert app_mod._check_schema(shallow) is True


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "object", "properties": {"a": {"type": "bogus"}}},
        {"anyOf": [{"type": "bogus"}]},
        {"type": "array", "items": {"type": "bogus"}},
        {"properties": {"a": {"oneOf": [{"type": "bogus"}]}}},
    ],
)
def test_invalid_nested_schema_is_422_via_run_and_stream(client, schema):
    for path in ("/run", "/stream"):
        response = client.post(path, json={"input": "hi", "output_schema": schema})
        assert response.status_code == 422, path
        assert response.json() == {"detail": "output_schema is not a valid JSON Schema"}, path


def test_typeless_schema_accepted_via_endpoint(client):
    response = client.post(
        "/run",
        json={"input": "hi", "output_schema": {"properties": {"a": {"type": "string"}}}},
    )
    assert response.status_code == 200


def test_oversized_output_schema_is_422(client):
    schema = {"type": "object", "description": "x" * 17000}
    assert len(json.dumps(schema)) > 16000
    response = client.post("/run", json={"input": "hi", "output_schema": schema})
    assert response.status_code == 422
    assert response.json() == {"detail": "output_schema too large"}


def test_unknown_tool_is_422_on_run_and_stream(client):
    for path in ("/run", "/stream"):
        response = client.post(path, json={"input": "hi", "tools": ["no-such-tool"]})
        assert response.status_code == 422, path
        assert response.json() == {"detail": "unknown tool"}, path


def test_validate_payload_direct(app_mod):
    app_mod._validate_payload(app_mod.RunRequest(input="hi"))  # no schema/tools: ok
    with pytest.raises(HTTPException) as err:
        app_mod._validate_payload(app_mod.RunRequest(input="hi", output_schema={"type": "bogus"}))
    assert err.value.status_code == 422


# ---------------------------------------------------------------- RunRequest model validation
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"input": 123},
        {"input": "x" * 32001},
        {"input": "hi", "system": "x" * 8001},
        {"input": "hi", "conversation_id": "x" * 129},
        {"input": "hi", "tools": ["echo"] * 17},
        {"input": "hi", "output_schema": "not-a-dict"},
        {"input": "hi", "tools": "echo"},
    ],
)
def test_run_request_model_rejects_bad_payloads(client, payload):
    response = client.post("/run", json=payload)
    assert response.status_code == 422
    assert "detail" in response.json()
    assert_security_headers(response)


def test_run_request_boundary_lengths_accepted(client):
    response = client.post(
        "/run",
        json={"input": "x" * 32000, "system": "s" * 8000, "conversation_id": "c" * 128},
    )
    assert response.status_code == 200


def test_malformed_json_body_is_422_not_500(client):
    response = client.post("/run", content=b"{not json", headers={"Content-Type": "application/json"})
    assert response.status_code == 422


# ---------------------------------------------------------------- history / persist dependency failures
@pytest.mark.parametrize("path", ["/run", "/stream"])
def test_history_dependency_error_is_503(client, app_mod, monkeypatch, path):
    monkeypatch.setattr(app_mod.store, "get", raiser(app_mod.DependencyError("redis down")))
    response = client.post(path, json={"input": "hi", "conversation_id": cid()})
    assert response.status_code == 503
    assert response.json() == {"detail": "service unavailable"}


def test_reset_skips_history_read(client, app_mod, monkeypatch, conversation_id):
    monkeypatch.setattr(app_mod.store, "get", raiser(app_mod.DependencyError("redis down")))
    response = client.post(
        "/run",
        json={"input": "fresh", "conversation_id": conversation_id, "reset": True},
    )
    assert response.status_code == 200
    assert "remembered" not in response.json()["output"]


def test_history_or_503_direct(app_mod, monkeypatch):
    auth = app_mod.AuthContext("local", "default")
    payload = app_mod.RunRequest(input="hi", conversation_id=cid(), reset=True)
    assert app_mod._history_or_503(auth, payload) == []
    monkeypatch.setattr(app_mod.store, "get", raiser(app_mod.DependencyError("redis down")))
    with pytest.raises(HTTPException) as err:
        app_mod._history_or_503(auth, app_mod.RunRequest(input="hi", conversation_id=cid()))
    assert err.value.status_code == 503


def test_persist_failure_warns_but_run_succeeds(client, app_mod, monkeypatch, conversation_id):
    monkeypatch.setattr(app_mod.store, "append", raiser(app_mod.DependencyError("redis down")))
    response = client.post("/run", json={"input": "hi", "conversation_id": conversation_id})
    assert response.status_code == 200
    body = response.json()
    assert body["output"]
    assert "persistence_failed" in body["warnings"]


def test_persist_direct_returns_warning_or_none(app_mod, monkeypatch):
    auth = app_mod.AuthContext("local", "default")
    payload = app_mod.RunRequest(input="hi", conversation_id=cid())
    assert app_mod._persist(auth, payload, "answer") is None
    monkeypatch.setattr(app_mod.store, "append", raiser(app_mod.DependencyError("redis down")))
    assert app_mod._persist(auth, payload, "answer") == "persistence_failed"


def test_stream_persist_failure_still_streams_answer(client, app_mod, monkeypatch, conversation_id):
    """Stream has no warnings channel: persistence failure is silent there."""
    monkeypatch.setattr(app_mod.store, "append", raiser(app_mod.DependencyError("redis down")))
    response = client.post("/stream", json={"input": "hi", "conversation_id": conversation_id})
    assert response.status_code == 200
    assert "[stream error]" not in response.text
    assert response.text.strip()


# ---------------------------------------------------------------- delete_conversation
def test_delete_conversation_success_and_clears_history(client, conversation_id):
    client.post("/run", json={"input": "first", "conversation_id": conversation_id})
    response = client.delete(f"/conversations/{conversation_id}")
    assert response.status_code == 200
    assert response.json() == {"deleted": True, "conversation_id": conversation_id}
    again = client.post("/run", json={"input": "second", "conversation_id": conversation_id})
    assert "remembered" not in again.json()["output"]


def test_delete_unknown_conversation_is_idempotent(client):
    response = client.delete(f"/conversations/{cid()}")
    assert response.status_code == 200
    assert response.json()["deleted"] is True


def test_delete_oversized_conversation_id_is_422(client):
    response = client.delete(f"/conversations/{'x' * 129}")
    assert response.status_code == 422
    assert response.json() == {"detail": "invalid conversation_id"}
    assert client.delete(f"/conversations/{'x' * 128}").status_code == 200


def test_delete_dependency_error_is_503(client, app_mod, monkeypatch):
    monkeypatch.setattr(app_mod.store, "clear", raiser(app_mod.DependencyError("redis down")))
    response = client.delete(f"/conversations/{cid()}")
    assert response.status_code == 503
    assert response.json() == {"detail": "service unavailable"}


# ---------------------------------------------------------------- /run error mapping
def test_run_busy_semaphore_is_503_with_retry_after(client, app_mod, monkeypatch):
    semaphore = FakeSemaphore(acquired=False)
    monkeypatch.setattr(app_mod, "_concurrency", lambda: semaphore)
    response = client.post("/run", json={"input": "hi"})
    assert response.status_code == 503
    assert response.json() == {"detail": "service busy"}
    assert response.headers["retry-after"] == "5"
    assert semaphore.release_calls == 0, "never acquired, must not release"


@pytest.mark.parametrize(
    "exc,status,detail",
    [
        ("rate", 429, "provider rate limited"),
        ("config", 503, "service misconfigured"),
        ("provider", 502, "provider error"),
        ("value", 502, "provider error"),
    ],
)
def test_run_provider_error_mapping(client, app_mod, monkeypatch, exc, status, detail):
    errors = {
        "rate": app_mod.ProviderRateLimit(42),
        "config": app_mod.ConfigError("secret config detail"),
        "provider": app_mod.ProviderError("secret upstream detail"),
        "value": ValueError("secret value detail"),
    }
    semaphore = FakeSemaphore(acquired=True)
    monkeypatch.setattr(app_mod, "_concurrency", lambda: semaphore)
    monkeypatch.setattr(app_mod, "run_agent", raiser(errors[exc]))
    response = client.post("/run", json={"input": "hi"})
    assert response.status_code == status
    assert response.json() == {"detail": detail}
    assert "secret" not in response.text, "internal detail must not leak"
    assert semaphore.release_calls == 1
    if exc == "rate":
        assert response.headers["retry-after"] == "42"


def test_run_success_body_shape(client, conversation_id):
    response = client.post("/run", json={"input": "hello", "conversation_id": conversation_id})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "output",
        "conversation_id",
        "tenant_id",
        "usage",
        "tool_events",
        "warnings",
        "trace_id",
        "structured_output",
    }
    assert body["conversation_id"] == conversation_id
    assert body["tenant_id"] == "local"
    assert re.fullmatch(r"[0-9a-f]{32}", body["trace_id"])
    assert body["warnings"] == []


def test_run_without_conversation_id_echoes_empty_string(client):
    body = client.post("/run", json={"input": "hello"}).json()
    assert body["conversation_id"] == ""


def test_run_auth_failure_recorded_in_metrics(client, configure_auth):
    configure_auth()
    before = metric_total(
        client.get("/metrics", headers={"X-API-Key": "tenant-a-secret"}).text, "agent_errors_total", endpoint="run"
    )
    assert client.post("/run", json={"input": "hi"}).status_code == 401
    after = metric_total(
        client.get("/metrics", headers={"X-API-Key": "tenant-a-secret"}).text, "agent_errors_total", endpoint="run"
    )
    assert after - before == 1


def test_run_busy_recorded_stream_auth_failure_not_recorded(client, app_mod, monkeypatch, configure_auth):
    """Busy-503 on /run is recorded; stream pre-flight auth failure still
    skips _record_request (known gap, see report)."""
    semaphore = FakeSemaphore(acquired=False)
    monkeypatch.setattr(app_mod, "_concurrency", lambda: semaphore)
    before = metric_total(client.get("/metrics").text, "agent_requests_total", endpoint="run", status="error")
    assert client.post("/run", json={"input": "hi"}).status_code == 503
    after = metric_total(client.get("/metrics").text, "agent_requests_total", endpoint="run", status="error")
    assert after - before == 1

    configure_auth()
    before = metric_total(
        client.get("/metrics", headers={"X-API-Key": "tenant-a-secret"}).text,
        "agent_requests_total",
        endpoint="stream",
        status="error",
    )
    assert client.post("/stream", json={"input": "hi"}).status_code == 401
    after = metric_total(
        client.get("/metrics", headers={"X-API-Key": "tenant-a-secret"}).text,
        "agent_requests_total",
        endpoint="stream",
        status="error",
    )
    assert after - before == 0


def test_auth_checked_before_payload_validation(client, configure_auth):
    configure_auth()
    response = client.post("/run", json={"input": "hi", "output_schema": {"type": "bogus"}})
    assert response.status_code == 401


def test_validation_checked_before_history(client, app_mod, monkeypatch):
    monkeypatch.setattr(app_mod.store, "get", raiser(app_mod.DependencyError("redis down")))
    response = client.post(
        "/run",
        json={"input": "hi", "conversation_id": cid(), "output_schema": {"type": "bogus"}},
    )
    assert response.status_code == 422


# ---------------------------------------------------------------- /stream
def test_stream_success_headers_and_trace_id(client):
    response = client.post("/stream", json={"input": "hello"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["x-trace-id"])
    assert "[stream error]" not in response.text
    assert_security_headers(response)


def test_stream_busy_semaphore_yields_error_marker(client, app_mod, monkeypatch):
    semaphore = FakeSemaphore(acquired=False)
    monkeypatch.setattr(app_mod, "_concurrency", lambda: semaphore)
    response = client.post("/stream", json={"input": "hi"})
    assert response.status_code == 200
    assert response.text == "\n[stream error]"
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["x-trace-id"])
    assert semaphore.release_calls == 0


@pytest.mark.parametrize("event_type", ["error", "refusal"])
def test_stream_error_event_yields_marker_after_partial_text(client, app_mod, monkeypatch, event_type):
    def fake_stream(*args, **kwargs):
        yield {"text": "partial "}
        yield {"type": event_type, "text": "must not leak"}

    monkeypatch.setattr(app_mod, "stream_agent", fake_stream)
    response = client.post("/stream", json={"input": "hi", "conversation_id": cid()})
    assert response.status_code == 200
    assert response.text == "partial \n[stream error]"
    assert "must not leak" not in response.text


@pytest.mark.parametrize("exc_name", ["ProviderRateLimit", "ProviderError", "RuntimeError", "ValueError"])
def test_stream_provider_exception_yields_fixed_marker(client, app_mod, monkeypatch, exc_name):
    exc = getattr(app_mod, exc_name, RuntimeError)
    error = exc(30) if exc_name == "ProviderRateLimit" else exc("secret upstream detail")

    def fake_stream(*args, **kwargs):
        yield {"text": "start "}
        raise error

    semaphore = FakeSemaphore(acquired=True)
    monkeypatch.setattr(app_mod, "_concurrency", lambda: semaphore)
    monkeypatch.setattr(app_mod, "stream_agent", fake_stream)
    response = client.post("/stream", json={"input": "hi"})
    assert response.status_code == 200
    assert response.text == "start \n[stream error]"
    assert "secret" not in response.text
    assert semaphore.release_calls == 1


def test_stream_invalid_structured_output_yields_marker_and_skips_persist(
    client, app_mod, monkeypatch, conversation_id
):
    def fake_stream(*args, **kwargs):
        yield {"text": "not json at all"}

    monkeypatch.setattr(app_mod, "stream_agent", fake_stream)
    response = client.post(
        "/stream",
        json={"input": "hi", "conversation_id": conversation_id, "output_schema": {"type": "object"}},
    )
    assert response.status_code == 200
    assert response.text == "not json at all\n[stream error]"
    assert app_mod.store.get("local", conversation_id) == []


def test_stream_valid_structured_output_no_marker_and_persists(client, app_mod, monkeypatch, conversation_id):
    def fake_stream(*args, **kwargs):
        yield {"text": '{"answer": 1}', "usage": {"input_tokens": 3, "output_tokens": 2}}

    monkeypatch.setattr(app_mod, "stream_agent", fake_stream)
    response = client.post(
        "/stream",
        json={"input": "hi", "conversation_id": conversation_id, "output_schema": {"type": "object"}},
    )
    assert response.status_code == 200
    assert response.text == '{"answer": 1}'
    history = app_mod.store.get("local", conversation_id)
    assert [item["content"] for item in history] == ["hi", '{"answer": 1}']


def test_stream_usage_events_aggregated_into_metrics(client, app_mod, monkeypatch):
    def fake_stream(*args, **kwargs):
        yield {"text": "hi", "usage": {"input_tokens": 5}}
        yield {"text": "", "usage": {"output_tokens": 4}}

    monkeypatch.setattr(app_mod, "stream_agent", fake_stream)
    before = client.get("/metrics").text
    before_in = metric_total(before, "agent_tokens_total", direction="input_tokens")
    before_out = metric_total(before, "agent_tokens_total", direction="output_tokens")
    assert client.post("/stream", json={"input": "hi"}).status_code == 200
    after = client.get("/metrics").text
    assert metric_total(after, "agent_tokens_total", direction="input_tokens") - before_in == 5
    assert metric_total(after, "agent_tokens_total", direction="output_tokens") - before_out == 4
