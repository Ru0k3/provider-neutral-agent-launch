"""Streaming parsers per provider, plus malformed and error streams.

Every provider stream must end with a done event carrying usage, tolerate
keep-alive/malformed lines without crashing, and surface provider errors
instead of hanging or silently truncating.
"""

import json
from unittest.mock import patch

import pytest
from conftest import fake_stream


def collect(app_mod, provider, fake, monkeypatch):
    monkeypatch.setenv("PROVIDER", provider)
    with patch.object(app_mod, "urlopen", fake):
        return list(app_mod.stream_agent("question", "system"))


def joined(events):
    return "".join(event.get("text", "") for event in events)


def test_mock_streaming_done_and_usage(app_mod, monkeypatch):
    events = collect(app_mod, "mock", None, monkeypatch)
    assert joined(events) == "Mock agent received: question"
    assert events[-1]["done"] is True
    assert events[-1]["usage"]["input_tokens"] > 0
    assert events[-1]["usage"]["output_tokens"] > 0


def test_claude_sse_stream(app_mod, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    lines = [
        b'data: {"type":"message_start","message":{"usage":{"input_tokens":4}}}\n\n',
        b'data: {"type":"ping"}\n\n',
        b'data: {"type":"content_block_delta","delta":{"text":"Hello"}}\n\n',
        b'data: {"type":"message_delta","usage":{"output_tokens":2}}\n\n',
        b'data: {"type":"message_stop"}\n\n',
    ]
    events = collect(app_mod, "claude", fake_stream(lines), monkeypatch)
    assert joined(events) == "Hello"
    assert events[-1]["done"] is True
    usage = {}
    for event in events:
        usage.update(event.get("usage") or {})
    assert usage == {"input_tokens": 4, "output_tokens": 2}


def test_gemini_sse_stream_key_in_header(app_mod, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "stream-key")
    monkeypatch.setenv("MODEL", "gemini-test")
    calls = []
    lines = [
        b'data: {"candidates":[{"content":{"parts":[{"text":"Hi"}]}}]}\n\n',
        b'data: {"candidates":[{"finishReason":"STOP"}],"usageMetadata":{"promptTokenCount":3,"candidatesTokenCount":1}}\n\n',
    ]
    events = collect(app_mod, "gemini", fake_stream(lines, calls), monkeypatch)
    assert joined(events) == "Hi"
    assert events[-1]["done"] is True
    request, _ = calls[0]
    assert "stream-key" not in request.full_url
    assert request.get_header("X-goog-api-key") == "stream-key"


def test_ollama_ndjson_stream(app_mod, monkeypatch):
    lines = [
        json.dumps({"message": {"content": "Hi"}, "done": False}).encode() + b"\n",
        b"\n",
        json.dumps({"message": {"content": "!"}, "done": True, "prompt_eval_count": 4, "eval_count": 2}).encode()
        + b"\n",
    ]
    events = collect(app_mod, "ollama", fake_stream(lines), monkeypatch)
    assert joined(events) == "Hi!"
    assert events[-1]["done"] is True
    assert events[-1]["usage"] == {"input_tokens": 4, "output_tokens": 2}


def test_openai_compatible_sse_stream(app_mod, monkeypatch):
    monkeypatch.setenv("BASE_URL", "https://example.com/v1")
    lines = [
        b'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\n',
        b'data: {"choices":[{"delta":{"content":"!"},"finish_reason":"stop"}],'
        b'"usage":{"prompt_tokens":4,"completion_tokens":2}}\n\n',
        b"data: [DONE]\n\n",
    ]
    events = collect(app_mod, "openai_compatible", fake_stream(lines), monkeypatch)
    assert joined(events) == "Hi!"
    assert events[-1]["done"] is True
    usage = {}
    for event in events:
        usage.update(event.get("usage") or {})
    assert usage.get("input_tokens", usage.get("prompt_tokens")) == 4
    assert usage.get("output_tokens", usage.get("completion_tokens")) == 2


@pytest.mark.parametrize("provider", ["claude", "gemini", "openai_compatible"])
def test_malformed_sse_lines_do_not_crash_stream(app_mod, monkeypatch, provider):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    monkeypatch.setenv("GEMINI_API_KEY", "key")
    monkeypatch.setenv("BASE_URL", "https://example.com/v1")
    lines = [
        b": keep-alive comment\n\n",
        b"data: {not json\n\n",
        b"data: \n\n",
        b"garbage line without prefix\n\n",
        b"data: [DONE]\n\n",
    ]
    events = collect(app_mod, provider, fake_stream(lines), monkeypatch)
    assert isinstance(events, list)


def test_malformed_ollama_line_does_not_crash_stream(app_mod, monkeypatch):
    lines = [
        b"not json at all\n",
        json.dumps({"message": {"content": "ok"}, "done": True}).encode() + b"\n",
    ]
    try:
        events = collect(app_mod, "ollama", fake_stream(lines), monkeypatch)
    except (json.JSONDecodeError, ValueError):
        pytest.fail("malformed NDJSON line should be skipped or surfaced as a stream error event")
    assert "ok" in joined(events)


def test_stream_provider_error_surfaces(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    with patch.object(app_mod, "urlopen", side_effect=OSError("connection reset")):
        with pytest.raises((OSError, RuntimeError, app_mod.ProviderError)):
            list(app_mod.stream_agent("question", "system"))


def test_stream_endpoint_mock(client, conversation_id):
    response = client.post("/stream", json={"input": "hello stream", "conversation_id": conversation_id})
    assert response.status_code == 200
    assert "Mock agent received: hello stream" in response.text


def test_stream_endpoint_provider_error_is_reported_not_hung(client, app_mod, monkeypatch, configure_auth):
    keys = configure_auth()
    monkeypatch.setenv("PROVIDER", "claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    with patch.object(app_mod, "urlopen", side_effect=OSError("internal-secret-detail")):
        response = client.post("/stream", headers={"X-API-Key": keys["tenant-a"]}, json={"input": "hello"})
    assert response.status_code in {200, 502}
    assert "internal-secret-detail" not in response.text
