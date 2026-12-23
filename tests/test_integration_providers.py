"""Credential-gated live provider tests.

These tests never contain API keys and never run by default. They run only
when RUN_LIVE_INTEGRATION=true and the provider's credentials are supplied
through the environment (in CI, from the secret store, injected at step
level for the test step only).

Model IDs: set CLAUDE_MODEL / GEMINI_MODEL / OPENAI_MODEL / OLLAMA_MODEL to
a current model ID from the provider's own documentation. The defaults
below are only a starting point and go stale; when a provider retires a
model, update the CI secret first and this default in the same change, and
note the verification date in the commit message. Never guess a model ID
from memory for a release.
"""

import os

import pytest
from conftest import text_of

pytestmark = pytest.mark.integration

PROMPT = "Reply with the single word: ok"
SYSTEM = "You are a test provider. Follow the instruction exactly."


def require(name):
    if os.getenv("RUN_LIVE_INTEGRATION", "false").lower() not in {"1", "true", "yes"}:
        pytest.skip("live integration tests require RUN_LIVE_INTEGRATION=true")
    value = os.getenv(name)
    if not value:
        pytest.skip(f"{name} is not configured; live provider test skipped")
    return value


def assert_ok_reply(output):
    text = text_of(output).strip()
    assert text, "provider returned empty output"
    assert "ok" in text.lower(), f"expected an 'ok' reply, got: {text[:200]!r}"
    assert len(text) <= 200, f"reply should be one short word, got {len(text)} chars"


def test_live_claude(app_mod, monkeypatch):
    key = require("CLAUDE_API_KEY")
    monkeypatch.setenv("PROVIDER", "claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", key)
    monkeypatch.setenv("MODEL", os.getenv("CLAUDE_MODEL", "claude-sonnet-5-6"))
    assert_ok_reply(app_mod.run_agent(PROMPT, SYSTEM))


def test_live_gemini(app_mod, monkeypatch):
    require("GEMINI_API_KEY")
    monkeypatch.setenv("PROVIDER", "gemini")
    monkeypatch.setenv("MODEL", os.getenv("GEMINI_MODEL", "gemini-3.8-flash"))
    assert_ok_reply(app_mod.run_agent(PROMPT, SYSTEM))


def test_live_openai_compatible(app_mod, monkeypatch):
    key = require("OPENAI_API_KEY")
    monkeypatch.setenv("PROVIDER", "openai_compatible")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", key)
    monkeypatch.setenv("BASE_URL", os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    monkeypatch.setenv("MODEL", os.getenv("OPENAI_MODEL", "gpt-5.4-mini"))
    assert_ok_reply(app_mod.run_agent(PROMPT, SYSTEM))


def test_live_ollama(app_mod, monkeypatch):
    """Optional: set OLLAMA_LIVE_BASE_URL (and OLLAMA_MODEL) to a reachable
    Ollama server. No key is needed, so this is gated on the URL alone."""
    base_url = require("OLLAMA_LIVE_BASE_URL")
    monkeypatch.setenv("PROVIDER", "ollama")
    monkeypatch.setenv("BASE_URL", base_url)
    monkeypatch.setenv("MODEL", os.getenv("OLLAMA_MODEL", "gemma4:e4b"))
    assert_ok_reply(app_mod.run_agent(PROMPT, SYSTEM))


def test_live_streaming_gemini(app_mod, monkeypatch):
    """Optional live streaming check against the Gemini SSE path."""
    require("GEMINI_API_KEY")
    monkeypatch.setenv("PROVIDER", "gemini")
    monkeypatch.setenv("MODEL", os.getenv("GEMINI_MODEL", "gemini-3.8-flash"))
    events = list(app_mod.stream_agent(PROMPT, SYSTEM))
    assert events, "stream produced no events"
    assert events[-1].get("done") is True, "stream must end with a done event"
    assert_ok_reply("".join(event.get("text", "") for event in events))
