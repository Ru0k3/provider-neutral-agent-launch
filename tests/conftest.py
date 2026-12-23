"""Shared fixtures and fakes for the whole suite.

Isolation rules every test can rely on:

- Environment is reset per test: provider is ``mock``, auth is off, no
  provider keys, no Redis. Tests opt into anything else with ``monkeypatch``
  so the change is undone automatically. Live integration tests are the one
  exception: they keep the operator-supplied environment.
- In-process app state (conversation store, rate limiters, auth-failure
  counters) is cleared before and after each test, and mutable settings a
  test may tune (rate limit, turn cap, TTL) are restored afterwards.
- Conversation IDs come from the ``conversation_id`` fixture (a fresh UUID
  per test), so tests never share history by reusing a literal ID.
"""

import hashlib
import json
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "examples" / "render-agent"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import app as app_module  # noqa: E402

# Every environment variable the example service or the scripts read. Clearing
# the full set (not just the obvious few) stops a developer shell or a CI job
# from leaking provider keys, limits, or a Redis URL into unit tests.
SERVICE_ENV_VARS = [
    "PROVIDER",
    "MODEL",
    "BASE_URL",
    "MAX_TOKENS",
    "REQUEST_TIMEOUT_SECONDS",
    "REQUIRE_API_KEY",
    "AGENT_API_KEYS",
    "DEFAULT_TENANT_ID",
    "RATE_LIMIT_REQUESTS_PER_MINUTE",
    "REDIS_URL",
    "CONVERSATION_TTL_SECONDS",
    "MAX_CONVERSATION_TURNS",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "ANTHROPIC_API_KEY",
    "CLAUDE_API_KEY",
    "OPENAI_API_KEY",
    "OPENAI_COMPATIBLE_API_KEY",
    "OPENAI_BASE_URL",
    "OLLAMA_BENCHMARK",
    "CLAUDE_MODEL",
    "FAILED_AUTH_LIMIT_PER_MINUTE",
    "GEMINI_MODEL",
    "MAX_CONCURRENCY",
    "MAX_HISTORY_CHARS",
    "MAX_LOCAL_CONVERSATIONS",
    "MAX_OUTPUT_CHARS",
    "MAX_RESPONSE_BYTES",
    "MAX_TOOL_ROUNDS",
    "OLLAMA_API_KEY",
    "OLLAMA_MODEL",
    "OPENAI_COMPATIBLE_MODEL",
    "TOTAL_DEADLINE_SECONDS",
    "RUN_LIVE_INTEGRATION",
]


def _stateful_objects():
    """App-level objects that hold per-test mutable state, found by shape.

    Matching on shape (a ``_local`` dict) rather than a fixed name list means
    a renamed or newly added limiter still gets reset instead of leaking
    counters into the next test.
    """
    objects = []
    for name in dir(app_module):
        obj = getattr(app_module, name)
        if isinstance(getattr(obj, "_local", None), dict):
            objects.append(obj)
    return objects


def _clear_state():
    for obj in _stateful_objects():
        obj._local.clear()


@pytest.fixture(autouse=True)
def isolate_service_environment(request, monkeypatch):
    if request.node.get_closest_marker("integration") is not None:
        # Live tests use the operator's real configuration on purpose. State
        # is still cleared so a live run cannot inherit unit-test history.
        _clear_state()
        yield
        _clear_state()
        return

    for name in SERVICE_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PROVIDER", "mock")

    # Snapshot mutable settings tests are allowed to tune, restore after.
    saved = []
    for obj in _stateful_objects():
        for attr in ("limit", "max_turns", "ttl"):
            if hasattr(obj, attr):
                saved.append((obj, attr, getattr(obj, attr)))
    _clear_state()
    yield
    _clear_state()
    for obj, attr, value in saved:
        setattr(obj, attr, value)


@pytest.fixture
def app_mod():
    return app_module


@pytest.fixture
def client():
    # raise_server_exceptions=False so error-path tests assert on the HTTP
    # status and body a real client would see, not on a re-raised exception.
    return TestClient(app_module.app, raise_server_exceptions=False)


@pytest.fixture
def conversation_id():
    return f"test-{uuid.uuid4()}"


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


@pytest.fixture
def configure_auth(monkeypatch):
    """Turn on API-key auth with two tenants; returns {tenant: clear key}."""

    def _configure(keys=None):
        keys = keys or {"tenant-a": "tenant-a-secret", "tenant-b": "tenant-b-secret"}
        monkeypatch.setenv("REQUIRE_API_KEY", "true")
        monkeypatch.setenv(
            "AGENT_API_KEYS",
            json.dumps({tenant: hash_key(key) for tenant, key in keys.items()}),
        )
        return keys

    return _configure


def text_of(result) -> str:
    """Output text from run_agent, whether it returns str or a result object."""
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        return str(result.get("output", ""))
    return str(getattr(result, "output", result))


class FakeResponse:
    """Minimal urlopen response carrying a JSON payload."""

    def __init__(self, payload):
        self.payload = payload

    def read(self):
        if isinstance(self.payload, (bytes, str)):
            return self.payload.encode() if isinstance(self.payload, str) else self.payload
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeStreamingResponse:
    """Minimal urlopen response that iterates raw stream lines."""

    def __init__(self, lines):
        self.lines = lines

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def __iter__(self):
        return iter(self.lines)


def capture_urlopen(payload):
    """Return (calls, fake_urlopen); calls records (request, timeout)."""
    calls = []

    def _urlopen(request, timeout=None, **kwargs):
        calls.append((request, timeout))
        return FakeResponse(payload)

    return calls, _urlopen


def fake_stream(lines, calls=None):
    def _urlopen(request, timeout=None, **kwargs):
        if calls is not None:
            calls.append((request, timeout))
        return FakeStreamingResponse(lines)

    return _urlopen
