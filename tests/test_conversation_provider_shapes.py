"""Full conversation payloads per provider: history, system, role mapping.

Assertions cover the complete payload a provider receives (not just a
prefix), so dropped turns, a lost system prompt, or a wrong role name fail.
"""

import json
from unittest.mock import patch

from conftest import capture_urlopen, text_of

HISTORY = [
    {"role": "user", "content": "My name is Alex."},
    {"role": "assistant", "content": "Hello Alex."},
]

RESPONSES = {
    "claude": {"content": [{"type": "text", "text": "Alex"}]},
    "gemini": {"candidates": [{"content": {"parts": [{"text": "Alex"}]}}]},
    "ollama": {"message": {"content": "Alex"}},
    "openai_compatible": {"choices": [{"message": {"content": "Alex"}}]},
}


def run_with(app_mod, provider, monkeypatch):
    monkeypatch.setenv("PROVIDER", provider)
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key")
    monkeypatch.setenv("MODEL", f"{provider}-test-model")
    monkeypatch.setenv("BASE_URL", "https://provider.example/api")
    calls, fake = capture_urlopen(RESPONSES[provider])
    with patch.object(app_mod, "urlopen", fake):
        result = app_mod.run_agent("What is my name?", "Be concise.", HISTORY)
    assert text_of(result) == "Alex"
    request, _ = calls[0]
    return request, json.loads(request.data)


def test_claude_receives_system_and_full_history(app_mod, monkeypatch):
    request, payload = run_with(app_mod, "claude", monkeypatch)
    assert payload["model"] == "claude-test-model"
    assert payload["system"] == "Be concise."
    assert payload["messages"] == HISTORY + [{"role": "user", "content": "What is my name?"}]
    assert request.get_header("X-api-key") == "test-anthropic-key"


def test_gemini_maps_assistant_to_model_and_keeps_system(app_mod, monkeypatch):
    request, payload = run_with(app_mod, "gemini", monkeypatch)
    assert payload["systemInstruction"] == {"parts": [{"text": "Be concise."}]}
    assert payload["contents"] == [
        {"role": "user", "parts": [{"text": "My name is Alex."}]},
        {"role": "model", "parts": [{"text": "Hello Alex."}]},
        {"role": "user", "parts": [{"text": "What is my name?"}]},
    ]
    assert "test-gemini-key" not in request.full_url
    assert request.get_header("X-goog-api-key") == "test-gemini-key"


def test_ollama_receives_system_and_full_history(app_mod, monkeypatch):
    _, payload = run_with(app_mod, "ollama", monkeypatch)
    assert payload["model"] == "ollama-test-model"
    assert payload["stream"] is False
    assert payload["messages"] == (
        [{"role": "system", "content": "Be concise."}] + HISTORY + [{"role": "user", "content": "What is my name?"}]
    )


def test_openai_compatible_receives_system_and_full_history(app_mod, monkeypatch):
    _, payload = run_with(app_mod, "openai_compatible", monkeypatch)
    assert payload["model"] == "openai_compatible-test-model"
    assert payload["messages"] == (
        [{"role": "system", "content": "Be concise."}] + HISTORY + [{"role": "user", "content": "What is my name?"}]
    )
