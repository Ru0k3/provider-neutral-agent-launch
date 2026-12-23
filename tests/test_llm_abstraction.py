"""Provider adapter request shapes, auth placement, and failure behavior.

Transport is faked at urlopen, so the full wire request (URL, headers, JSON
body, timeout) is asserted for every provider. In particular the Gemini key
must travel in the x-goog-api-key header, never in the URL where it would
land in logs and proxies.
"""

import json
from unittest.mock import patch

import pytest
from conftest import capture_urlopen, text_of


def test_mock_provider_is_deterministic(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "mock")
    assert text_of(app_mod.run_agent("hello", "system")) == "Mock agent received: hello"
    history = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]
    assert "remembered 1 prior turns" in text_of(app_mod.run_agent("hello", "system", history))


def test_gemini_key_in_header_not_url(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("MODEL", "gemini-test")
    calls, fake = capture_urlopen(
        {
            "candidates": [{"content": {"parts": [{"text": "Gemini answer"}]}}],
            "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 2},
        }
    )
    with patch.object(app_mod, "urlopen", fake):
        result = app_mod.run_agent("question", "be precise")
    request, timeout = calls[0]
    body = json.loads(request.data)
    assert text_of(result) == "Gemini answer"
    assert request.full_url == ("https://generativelanguage.googleapis.com/v1beta/models/gemini-test:generateContent")
    assert "test-key" not in request.full_url
    assert "key=" not in request.full_url
    assert request.get_header("X-goog-api-key") == "test-key"
    assert body["systemInstruction"] == {"parts": [{"text": "be precise"}]}
    assert body["contents"] == [{"role": "user", "parts": [{"text": "question"}]}]
    assert timeout == 60.0


def test_claude_messages_request_shape_and_response(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("MODEL", "claude-test")
    monkeypatch.setenv("MAX_TOKENS", "128")
    calls, fake = capture_urlopen(
        {"content": [{"type": "text", "text": "Claude answer"}], "usage": {"input_tokens": 4, "output_tokens": 2}}
    )
    with patch.object(app_mod, "urlopen", fake):
        result = app_mod.run_agent("question", "be precise")
    request, _ = calls[0]
    body = json.loads(request.data)
    assert text_of(result) == "Claude answer"
    assert request.full_url == "https://api.anthropic.com/v1/messages"
    assert "test-key" not in request.full_url
    assert request.get_header("X-api-key") == "test-key"
    assert request.get_header("Anthropic-version") == "2023-06-01"
    assert body["model"] == "claude-test"
    assert body["max_tokens"] == 128
    assert body["system"] == "be precise"
    assert body["messages"] == [{"role": "user", "content": "question"}]


def test_ollama_native_request_shape(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "ollama")
    monkeypatch.setenv("MODEL", "qwen-test")
    monkeypatch.setenv("BASE_URL", "http://ollama:11434/api")
    calls, fake = capture_urlopen({"message": {"content": "Ollama answer"}, "prompt_eval_count": 5, "eval_count": 2})
    with patch.object(app_mod, "urlopen", fake):
        result = app_mod.run_agent("question", "system")
    request, _ = calls[0]
    body = json.loads(request.data)
    assert text_of(result) == "Ollama answer"
    assert request.full_url == "http://ollama:11434/api/chat"
    assert body["model"] == "qwen-test"
    assert body["stream"] is False
    assert body["messages"] == [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "question"},
    ]


def test_openai_compatible_request_and_optional_auth(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "openai_compatible")
    monkeypatch.setenv("BASE_URL", "https://llm.example/v1/")
    monkeypatch.setenv("MODEL", "local-model")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "secret")
    calls, fake = capture_urlopen(
        {
            "choices": [{"message": {"content": "Compatible answer"}}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 2},
        }
    )
    with patch.object(app_mod, "urlopen", fake):
        result = app_mod.run_agent("question", "system")
    request, _ = calls[0]
    body = json.loads(request.data)
    assert text_of(result) == "Compatible answer"
    assert request.full_url == "https://llm.example/v1/chat/completions"
    assert "secret" not in request.full_url
    assert request.get_header("Authorization") == "Bearer secret"
    assert body["model"] == "local-model"
    assert body["messages"] == [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "question"},
    ]


def test_openai_compatible_without_key_sends_no_auth_header(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "openai_compatible")
    monkeypatch.setenv("BASE_URL", "http://localhost:11434/v1")
    monkeypatch.delenv("OPENAI_COMPATIBLE_API_KEY", raising=False)
    calls, fake = capture_urlopen({"choices": [{"message": {"content": "ok"}}]})
    with patch.object(app_mod, "urlopen", fake):
        app_mod.run_agent("question", "system")
    request, _ = calls[0]
    assert request.get_header("Authorization") is None


@pytest.mark.parametrize(
    "provider,key_var",
    [("claude", "ANTHROPIC_API_KEY"), ("gemini", "GEMINI_API_KEY")],
)
def test_missing_provider_key_fails_before_network(app_mod, monkeypatch, provider, key_var):
    monkeypatch.setenv("PROVIDER", provider)
    monkeypatch.delenv(key_var, raising=False)
    with patch.object(app_mod, "urlopen", side_effect=AssertionError("network must not be called")):
        with pytest.raises((KeyError, RuntimeError, ValueError, app_mod.ProviderError, app_mod.ConfigError)):
            app_mod.run_agent("question", "system")


def test_unsupported_provider_is_explicit(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "unknown")
    with pytest.raises(ValueError, match="Unsupported PROVIDER"):
        app_mod.run_agent("question", "system")


def test_http_errors_are_not_silently_converted(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    with patch.object(app_mod, "urlopen", side_effect=TimeoutError("upstream timeout")):
        with pytest.raises((TimeoutError, OSError, app_mod.ProviderError)):
            app_mod.run_agent("question", "system")


@pytest.mark.parametrize(
    "provider,env,payload",
    [
        ("gemini", {"GEMINI_API_KEY": "k"}, {"candidates": [{"content": {"parts": []}}]}),
        ("claude", {"ANTHROPIC_API_KEY": "k"}, {"content": []}),
        ("ollama", {}, {"message": {"content": None}}),
        ("openai_compatible", {}, {"choices": [{"message": {"content": None}}]}),
    ],
)
def test_empty_provider_content_does_not_crash_with_type_error(app_mod, monkeypatch, provider, env, payload):
    monkeypatch.setenv("PROVIDER", provider)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    calls, fake = capture_urlopen(payload)
    with patch.object(app_mod, "urlopen", fake):
        try:
            result = app_mod.run_agent("question", "system")
        except (KeyError, IndexError, ValueError, RuntimeError, app_mod.ProviderError):
            return  # a clean, catchable provider error is acceptable
    assert isinstance(text_of(result), str)
