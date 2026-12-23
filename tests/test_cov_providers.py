"""Coverage for provider message shapes, calls, parsers, and mock structure.

Every provider interaction is faked at ``app.urlopen``; parser tests call the
pure parsers directly. Assertions pin exact wire payloads, reply text, usage,
tool calls/events, finish reasons, and error type/message.
"""

import json
from unittest.mock import patch

import pytest
from conftest import FakeResponse

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}
ITEMS = [
    {"type": "text", "role": "user", "content": "hi"},
    {"type": "text", "role": "assistant", "content": "hello"},
    {"type": "tool_call", "id": "call-1", "name": "echo", "args": {"text": "hi"}},
    {"type": "tool_result", "id": "call-1", "name": "echo", "content": "hi"},
    {"type": "tool_call", "name": "get_time"},
    {"type": "tool_result", "name": "get_time"},
]


def make_tool(app_mod, name="echo", description="Echo text back"):
    return app_mod.Tool(
        name=name,
        schema={"type": "object", "properties": {"text": {"type": "string"}}},
        handler=lambda args: str(args.get("text", "")),
        description=description,
    )


def run_call(app_mod, monkeypatch, provider, payload, *, items=None, tools=None, schema=None, env=None, calls=None):
    """Call _call_provider against a fake transport; return (reply, calls)."""
    if calls is None:
        calls = []
    for name in (
        "GEMINI_MODEL",
        "CLAUDE_MODEL",
        "OLLAMA_MODEL",
        "OPENAI_COMPATIBLE_MODEL",
        "OLLAMA_API_KEY",
        "OPENAI_COMPATIBLE_API_KEY",
        "BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MODEL", f"{provider}-model")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "claude-key")
    monkeypatch.setenv("MAX_TOKENS", "321")
    for name, value in (env or {}).items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)

    def fake_urlopen(request, timeout=None, **kwargs):
        calls.append((request, timeout))
        return FakeResponse(payload)

    with patch.object(app_mod, "urlopen", fake_urlopen):
        reply = app_mod._call_provider(
            provider, "be precise", ITEMS[:1] if items is None else items, tools or [], schema, None
        )
    return reply, calls


def body_of(calls, index=0):
    return json.loads(calls[index][0].data)


# ---------------------------------------------------------- _provider_messages
@pytest.mark.parametrize(
    "provider,expected",
    [
        (
            "gemini",
            [
                {"role": "user", "parts": [{"text": "hi"}]},
                {"role": "model", "parts": [{"text": "hello"}]},
                {"role": "model", "parts": [{"functionCall": {"name": "echo", "args": {"text": "hi"}}}]},
                {"role": "user", "parts": [{"functionResponse": {"name": "echo", "response": {"result": "hi"}}}]},
                {"role": "model", "parts": [{"functionCall": {"name": "get_time", "args": {}}}]},
                {"role": "user", "parts": [{"functionResponse": {"name": "get_time", "response": {"result": ""}}}]},
            ],
        ),
        (
            "claude",
            [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"},
                {
                    "role": "assistant",
                    "content": [{"type": "tool_use", "id": "call-1", "name": "echo", "input": {"text": "hi"}}],
                },
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call-1", "content": "hi"}]},
                # No id: the tool name is used as the id for both directions.
                {
                    "role": "assistant",
                    "content": [{"type": "tool_use", "id": "get_time", "name": "get_time", "input": {}}],
                },
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "get_time", "content": ""}]},
            ],
        ),
        (
            "ollama",
            [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"type": "function", "id": "call-1", "function": {"name": "echo", "arguments": {"text": "hi"}}}
                    ],
                },
                {"role": "tool", "content": "hi", "tool_name": "echo"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"type": "function", "function": {"name": "get_time", "arguments": {}}}],
                },
                {"role": "tool", "content": "", "tool_name": "get_time"},
            ],
        ),
        (
            "openai_compatible",
            [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "type": "function",
                            "id": "call-1",
                            "function": {"name": "echo", "arguments": '{"text": "hi"}'},
                        }
                    ],
                },
                {"role": "tool", "content": "hi", "tool_call_id": "call-1"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"type": "function", "function": {"name": "get_time", "arguments": "{}"}}],
                },
                # No id: tool_call_id is omitted entirely.
                {"role": "tool", "content": ""},
            ],
        ),
    ],
)
def test_provider_messages_exact_wire_shape(app_mod, provider, expected):
    assert app_mod._provider_messages(ITEMS, provider) == expected


@pytest.mark.parametrize("provider", ["gemini", "claude", "ollama", "openai_compatible"])
def test_provider_messages_empty_and_unknown_kind_is_text(app_mod, provider):
    assert app_mod._provider_messages([], provider) == []
    # An unrecognised item type falls into the text branch for every provider,
    # and a missing "type" defaults to text.
    items = [{"type": "image", "role": "user", "content": "look"}, {"role": "assistant", "content": "seen"}]
    messages = app_mod._provider_messages(items, provider)
    assert len(messages) == 2
    if provider == "gemini":
        assert messages == [
            {"role": "user", "parts": [{"text": "look"}]},
            {"role": "model", "parts": [{"text": "seen"}]},
        ]
    else:
        assert messages == [{"role": "user", "content": "look"}, {"role": "assistant", "content": "seen"}]


def test_provider_messages_gemini_non_assistant_roles_become_user(app_mod):
    items = [{"type": "text", "role": role, "content": role} for role in ("system", "tool", "user", "assistant")]
    assert [m["role"] for m in app_mod._provider_messages(items, "gemini")] == ["user", "user", "user", "model"]


def test_provider_messages_unknown_provider_uses_openai_like_shape(app_mod):
    # Anything that is not gemini/claude/ollama lands in the else branch:
    # dict arguments (not JSON) and tool_call_id when an id is present.
    assert app_mod._provider_messages(ITEMS[2:4], "something-else") == [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"type": "function", "id": "call-1", "function": {"name": "echo", "arguments": {"text": "hi"}}}
            ],
        },
        {"role": "tool", "content": "hi", "tool_call_id": "call-1"},
    ]


@pytest.mark.parametrize(
    "provider,item",
    [
        ("gemini", {"type": "tool_call", "args": {}}),
        ("gemini", {"type": "tool_result", "content": "x"}),
        ("claude", {"type": "tool_call", "args": {}}),
        ("claude", {"type": "tool_result", "content": "x"}),
        ("ollama", {"type": "tool_call", "args": {}}),
        ("ollama", {"type": "tool_result", "content": "x"}),
        ("openai_compatible", {"type": "tool_call", "args": {}}),
        ("gemini", {"type": "text", "content": "x"}),
        ("claude", {"type": "text", "role": "user"}),
        ("ollama", {"type": "text", "role": "user"}),
    ],
)
def test_provider_messages_missing_required_key_raises_key_error(app_mod, provider, item):
    with pytest.raises(KeyError):
        app_mod._provider_messages([item], provider)


def test_provider_messages_openai_tool_result_without_name_is_allowed(app_mod):
    # OpenAI-shaped tool results never read "name" (id only), unlike ollama.
    assert app_mod._provider_messages(
        [{"type": "tool_result", "id": "c9", "content": "done"}], "openai_compatible"
    ) == [{"role": "tool", "content": "done", "tool_call_id": "c9"}]


# ---------------------------------------------------------- _tool_declarations
@pytest.mark.parametrize(
    "provider,expected",
    [
        (
            "claude",
            [
                {
                    "name": "echo",
                    "description": "Echo text back",
                    "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}},
                }
            ],
        ),
        (
            "gemini",
            [
                {
                    "functionDeclarations": [
                        {
                            "name": "echo",
                            "description": "Echo text back",
                            "parameters": {"type": "object", "properties": {"text": {"type": "string"}}},
                        }
                    ]
                }
            ],
        ),
        (
            "ollama",
            [
                {
                    "type": "function",
                    "function": {
                        "name": "echo",
                        "description": "Echo text back",
                        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}},
                    },
                }
            ],
        ),
        (
            "openai_compatible",
            [
                {
                    "type": "function",
                    "function": {
                        "name": "echo",
                        "description": "Echo text back",
                        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}},
                    },
                }
            ],
        ),
        (
            "unknown",
            [
                {
                    "type": "function",
                    "function": {
                        "name": "echo",
                        "description": "Echo text back",
                        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}},
                    },
                }
            ],
        ),
    ],
)
def test_tool_declarations_exact_shape(app_mod, provider, expected):
    assert app_mod._tool_declarations(provider, [make_tool(app_mod)]) == expected


@pytest.mark.parametrize("provider", ["claude", "gemini", "ollama", "openai_compatible"])
def test_tool_declarations_empty_and_multiple_keep_order(app_mod, provider):
    empty = app_mod._tool_declarations(provider, [])
    assert empty == ([{"functionDeclarations": []}] if provider == "gemini" else [])
    tools = [make_tool(app_mod, "echo"), make_tool(app_mod, "get_time", "Time")]
    declared = app_mod._tool_declarations(provider, tools)
    flat = declared[0]["functionDeclarations"] if provider == "gemini" else declared
    names = [d.get("name") or d["function"]["name"] for d in flat]
    assert names == ["echo", "get_time"]


# -------------------------------------------------------------- _parse_tool_args
@pytest.mark.parametrize(
    "raw,expected",
    [
        ({"text": "hi", "n": 1}, {"text": "hi", "n": 1}),
        ({}, {}),
        ('{"text": "hi"}', {"text": "hi"}),
        ("{}", {}),
        ("", {}),
        ("   ", {}),
        ("[1, 2]", {}),  # valid JSON, wrong type
        ('"text"', {}),
        ("123", {}),
        ("null", {}),
        ("true", {}),
        ("{not json", {}),
        ('{"text": }', {}),
        (None, {}),
        (123, {}),
        (1.5, {}),
        (True, {}),
        ([{"text": "hi"}], {}),
        (b'{"text": "hi"}', {}),
    ],
)
def test_parse_tool_args(app_mod, raw, expected):
    assert app_mod._parse_tool_args(raw) == expected


def test_parse_tool_args_dict_is_returned_as_is(app_mod):
    raw = {"text": "hi"}
    assert app_mod._parse_tool_args(raw) is raw


# --------------------------------------------------------------- _call_provider
def test_call_gemini_structured_and_tools_payload(app_mod, monkeypatch):
    payload = {
        "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": '{"answer": "42"}'}]}}],
        "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3},
    }
    reply, calls = run_call(
        app_mod,
        monkeypatch,
        "gemini",
        payload,
        tools=[make_tool(app_mod)],
        schema=SCHEMA,
        env={"MODEL": "models/gemini test"},
    )
    request, _ = calls[0]
    # Model is fully URL-quoted (slash and space), key stays in the header.
    assert request.full_url == (
        "https://generativelanguage.googleapis.com/v1beta/models/models%2Fgemini%20test:generateContent"
    )
    assert request.get_header("X-goog-api-key") == "gemini-key"
    assert body_of(calls) == {
        "systemInstruction": {"parts": [{"text": "be precise"}]},
        "contents": [{"role": "user", "parts": [{"text": "hi"}]}],
        "generationConfig": {"maxOutputTokens": 321, "responseMimeType": "application/json", "responseSchema": SCHEMA},
        "tools": [
            {
                "functionDeclarations": [
                    {
                        "name": "echo",
                        "description": "Echo text back",
                        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}},
                    }
                ]
            }
        ],
    }
    assert reply.text == '{"answer": "42"}'
    assert reply.usage == {"input_tokens": 7, "output_tokens": 3}
    assert reply.tool_calls == []
    assert reply.finish_reason == "STOP"


def test_call_gemini_without_schema_or_tools_omits_keys(app_mod, monkeypatch):
    payload = {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}
    reply, calls = run_call(app_mod, monkeypatch, "gemini", payload)
    body = body_of(calls)
    assert body["generationConfig"] == {"maxOutputTokens": 321}
    assert "tools" not in body
    assert reply.finish_reason is None


def test_call_claude_structured_and_tools_payload(app_mod, monkeypatch):
    payload = {
        "content": [{"type": "text", "text": '{"answer": "42"}'}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 9, "output_tokens": 4},
    }
    reply, calls = run_call(app_mod, monkeypatch, "claude", payload, tools=[make_tool(app_mod)], schema=SCHEMA)
    request, _ = calls[0]
    assert request.full_url == "https://api.anthropic.com/v1/messages"
    assert request.get_header("X-api-key") == "claude-key"
    assert request.get_header("Anthropic-version") == "2023-06-01"
    assert body_of(calls) == {
        "model": "claude-model",
        "max_tokens": 321,
        "system": "be precise",
        "messages": [{"role": "user", "content": "hi"}],
        "output_config": {"format": {"type": "json_schema", "schema": SCHEMA}},
        "tools": [
            {
                "name": "echo",
                "description": "Echo text back",
                "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}},
            }
        ],
    }
    assert (reply.text, reply.usage, reply.finish_reason) == (
        '{"answer": "42"}',
        {"input_tokens": 9, "output_tokens": 4},
        "end_turn",
    )


def test_call_claude_without_schema_or_tools_omits_keys(app_mod, monkeypatch):
    payload = {"content": [{"type": "text", "text": "ok"}]}
    _, calls = run_call(app_mod, monkeypatch, "claude", payload)
    body = body_of(calls)
    assert "output_config" not in body and "tools" not in body


def test_call_ollama_structured_tools_and_auth_payload(app_mod, monkeypatch):
    payload = {
        "message": {"content": '{"answer": "42"}'},
        "done_reason": "stop",
        "prompt_eval_count": 6,
        "eval_count": 2,
    }
    reply, calls = run_call(
        app_mod,
        monkeypatch,
        "ollama",
        payload,
        tools=[make_tool(app_mod)],
        schema=SCHEMA,
        env={"BASE_URL": "https://ollama.example/api/", "OLLAMA_API_KEY": "ollama-key"},
    )
    request, _ = calls[0]
    assert request.full_url == "https://ollama.example/api/chat"
    assert request.get_header("Authorization") == "Bearer ollama-key"
    assert body_of(calls) == {
        "model": "ollama-model",
        "stream": False,
        "messages": [{"role": "system", "content": "be precise"}, {"role": "user", "content": "hi"}],
        "options": {"num_predict": 321},
        "format": SCHEMA,
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "echo",
                    "description": "Echo text back",
                    "parameters": {"type": "object", "properties": {"text": {"type": "string"}}},
                },
            }
        ],
    }
    assert (reply.text, reply.usage, reply.finish_reason) == (
        '{"answer": "42"}',
        {"input_tokens": 6, "output_tokens": 2},
        "stop",
    )


def test_call_ollama_without_schema_tools_or_key(app_mod, monkeypatch):
    payload = {"message": {"content": "ok"}}
    _, calls = run_call(app_mod, monkeypatch, "ollama", payload)
    request, _ = calls[0]
    assert request.full_url == "http://localhost:11434/api/chat"
    assert request.get_header("Authorization") is None
    body = body_of(calls)
    assert "format" not in body and "tools" not in body


def test_call_openai_structured_tools_and_auth_payload(app_mod, monkeypatch):
    payload = {
        "choices": [{"finish_reason": "stop", "message": {"content": '{"answer": "42"}'}}],
        "usage": {"prompt_tokens": 8, "completion_tokens": 5},
    }
    reply, calls = run_call(
        app_mod,
        monkeypatch,
        "openai_compatible",
        payload,
        tools=[make_tool(app_mod)],
        schema=SCHEMA,
        env={"BASE_URL": "https://llm.example/v1", "OPENAI_COMPATIBLE_API_KEY": "compat-key"},
    )
    request, _ = calls[0]
    assert request.full_url == "https://llm.example/v1/chat/completions"
    assert request.get_header("Authorization") == "Bearer compat-key"
    assert body_of(calls) == {
        "model": "openai_compatible-model",
        "max_tokens": 321,
        "messages": [{"role": "system", "content": "be precise"}, {"role": "user", "content": "hi"}],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "agent_result", "schema": SCHEMA, "strict": True},
        },
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "echo",
                    "description": "Echo text back",
                    "parameters": {"type": "object", "properties": {"text": {"type": "string"}}},
                },
            }
        ],
    }
    assert (reply.text, reply.usage, reply.finish_reason) == (
        '{"answer": "42"}',
        {"input_tokens": 8, "output_tokens": 5},
        "stop",
    )


def test_call_openai_without_schema_tools_or_key(app_mod, monkeypatch):
    payload = {"choices": [{"message": {"content": "ok"}}]}
    _, calls = run_call(app_mod, monkeypatch, "openai_compatible", payload)
    request, _ = calls[0]
    assert request.full_url == "http://localhost:11434/v1/chat/completions"
    assert request.get_header("Authorization") is None
    body = body_of(calls)
    assert "response_format" not in body and "tools" not in body


@pytest.mark.parametrize("provider", ["mock", "unknown-provider"])
def test_call_provider_unsupported_raises_value_error(app_mod, monkeypatch, provider):
    calls = []
    with pytest.raises(ValueError, match=f"Unsupported PROVIDER: {provider}"):
        run_call(app_mod, monkeypatch, provider, {}, calls=calls)
    assert calls == []


def test_call_provider_unsupported_without_model_env(app_mod, monkeypatch):
    monkeypatch.delenv("MODEL", raising=False)
    with patch.object(app_mod, "urlopen", side_effect=AssertionError("network must not be called")):
        with pytest.raises(ValueError, match="Unsupported PROVIDER: unknown-provider"):
            app_mod._call_provider("unknown-provider", "sys", ITEMS[:1], [], None, None)


@pytest.mark.parametrize(
    "provider,payload,error,message",
    [
        ("gemini", {"promptFeedback": {"blockReason": "SAFETY"}}, "ProviderRefusal", "provider blocked the request"),
        ("claude", {"stop_reason": "refusal", "content": []}, "ProviderRefusal", "provider refused"),
        (
            "openai_compatible",
            {"choices": [{"finish_reason": "content_filter", "message": {"content": "x"}}]},
            "ProviderRefusal",
            "provider refused",
        ),
        ("ollama", {"error": "model not found"}, "ProviderError", "malformed provider response"),
    ],
)
def test_call_provider_refusal_and_error_payloads(app_mod, monkeypatch, provider, payload, error, message):
    calls = []
    with pytest.raises(getattr(app_mod, error), match=message) as excinfo:
        run_call(app_mod, monkeypatch, provider, payload, calls=calls)
    assert type(excinfo.value).__name__ == error
    assert len(calls) == 1


# ---------------------------------------------------------------- _parse_gemini
def test_parse_gemini_text_thoughts_calls_and_usage(app_mod):
    reply = app_mod._parse_gemini(
        {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {
                        "parts": [
                            {"thought": True, "text": "secret reasoning"},
                            "not-a-dict",
                            {"text": "Hel"},
                            {"text": "lo"},
                            {"functionCall": {"id": "g1", "name": "echo", "args": {"text": "hi"}}},
                            {"functionCall": {"name": "get_time", "args": '{"tz": "UTC"}'}},
                            {"inlineData": {"mimeType": "image/png"}},
                        ]
                    },
                }
            ],
            "usageMetadata": {
                "promptTokenCount": 10,
                "candidatesTokenCount": 4,
                "thoughtsTokenCount": 6,
                "cachedContentTokenCount": 2,
                "totalTokenCount": 20,
            },
        }
    )
    assert reply == app_mod._ProviderReply(
        text="Hello",
        usage={"input_tokens": 10, "output_tokens": 4, "reasoning_tokens": 6, "cache_read_tokens": 2},
        tool_calls=[
            {"id": "g1", "name": "echo", "args": {"text": "hi"}},
            {"id": None, "name": "get_time", "args": {"tz": "UTC"}},
        ],
        finish_reason="STOP",
    )


def test_parse_gemini_tool_only_and_truncation(app_mod):
    tool_only = app_mod._parse_gemini(
        {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"functionCall": {"name": "echo"}}]}}]}
    )
    assert tool_only.text == ""
    assert tool_only.tool_calls == [{"id": None, "name": "echo", "args": {}}]

    truncated = app_mod._parse_gemini(
        {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "partial ans"}]}}]}
    )
    assert (truncated.text, truncated.finish_reason) == ("partial ans", "MAX_TOKENS")


@pytest.mark.parametrize("finish", ["SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"])
def test_parse_gemini_safety_finish_is_refusal_even_with_text(app_mod, finish):
    with pytest.raises(app_mod.ProviderRefusal, match="provider blocked the response"):
        app_mod._parse_gemini({"candidates": [{"finishReason": finish, "content": {"parts": [{"text": "hi"}]}}]})


@pytest.mark.parametrize(
    "data",
    [
        {"promptFeedback": {"blockReason": "SAFETY"}},
        {"promptFeedback": {"blockReason": "OTHER"}, "candidates": [{"content": {"parts": [{"text": "hi"}]}}]},
    ],
)
def test_parse_gemini_prompt_block_is_refusal(app_mod, data):
    with pytest.raises(app_mod.ProviderRefusal, match="provider blocked the request"):
        app_mod._parse_gemini(data)


@pytest.mark.parametrize("feedback", [{}, {"blockReason": ""}, {"blockReason": None}, "nope", None, []])
def test_parse_gemini_empty_block_reason_is_not_refusal(app_mod, feedback):
    reply = app_mod._parse_gemini(
        {"promptFeedback": feedback, "candidates": [{"content": {"parts": [{"text": "ok"}]}}]}
    )
    assert reply.text == "ok" and reply.finish_reason is None


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"candidates": None},
        {"candidates": "x"},
        {"candidates": []},
        {"candidates": [None]},
        {"candidates": ["x"]},
        {"candidates": [{}]},
        {"candidates": [{"content": None}]},
        {"candidates": [{"content": "hi"}]},
        {"candidates": [{"content": {"parts": "hi"}}]},
        {"candidates": [{"content": {"parts": []}}]},
        {"candidates": [{"content": {"parts": [{"thought": True, "text": "thinking"}]}}]},
        {"candidates": [{"content": {"parts": [{"text": 123}]}}]},
        {"candidates": [{"content": {"parts": [{"functionCall": "echo"}]}}]},
        {"candidates": [{"content": {"parts": [{"functionCall": None}]}}]},
        {"candidates": [{"finishReason": "RECITATION", "content": {"parts": []}}]},
    ],
)
def test_parse_gemini_malformed(app_mod, data):
    with pytest.raises(app_mod.ProviderError, match="malformed provider response") as excinfo:
        app_mod._parse_gemini(data)
    assert type(excinfo.value) is app_mod.ProviderError


def test_parse_gemini_junk_usage_and_nonstring_finish(app_mod):
    reply = app_mod._parse_gemini(
        {
            "candidates": [{"finishReason": 7, "content": {"parts": [{"text": "ok"}]}}],
            "usageMetadata": {
                "promptTokenCount": True,
                "candidatesTokenCount": -1,
                "thoughtsTokenCount": 2.0,
                "cachedContentTokenCount": "3",
            },
        }
    )
    assert reply.usage == {"reasoning_tokens": 2}
    assert reply.finish_reason is None

    no_usage = app_mod._parse_gemini(
        {"candidates": [{"content": {"parts": [{"text": "ok"}]}}], "usageMetadata": "junk"}
    )
    assert no_usage.usage == {}


def test_parse_gemini_nonstring_call_id_and_name(app_mod):
    reply = app_mod._parse_gemini(
        {"candidates": [{"content": {"parts": [{"functionCall": {"id": 5, "name": 6, "args": [1]}}]}}]}
    )
    assert reply.tool_calls == [{"id": None, "name": "", "args": {}}]


# ---------------------------------------------------------------- _parse_claude
def test_parse_claude_text_thinking_calls_and_usage(app_mod):
    reply = app_mod._parse_claude(
        {
            "stop_reason": "tool_use",
            "content": [
                {"type": "thinking", "thinking": "secret reasoning"},
                "not-a-dict",
                {"type": "text", "text": "Hel"},
                {"type": "text", "text": "lo"},
                {"type": "tool_use", "id": "c1", "name": "echo", "input": {"text": "hi"}},
                {"type": "tool_use", "name": "get_time", "input": '{"tz": "UTC"}'},
                {"type": "server_tool_use", "name": "web_search", "input": {}},
            ],
            "usage": {
                "input_tokens": 11,
                "output_tokens": 5,
                "cache_read_input_tokens": 3,
                "cache_creation_input_tokens": 2,
            },
        }
    )
    assert reply == app_mod._ProviderReply(
        text="Hello",
        usage={"input_tokens": 11, "output_tokens": 5, "cache_read_tokens": 3, "cache_creation_tokens": 2},
        tool_calls=[
            {"id": "c1", "name": "echo", "args": {"text": "hi"}},
            {"id": None, "name": "get_time", "args": {"tz": "UTC"}},
        ],
        finish_reason="tool_use",
    )


def test_parse_claude_tool_only_and_truncation(app_mod):
    tool_only = app_mod._parse_claude(
        {"stop_reason": "tool_use", "content": [{"type": "tool_use", "id": "c1", "name": "echo", "input": {}}]}
    )
    assert tool_only.text == ""
    assert tool_only.tool_calls == [{"id": "c1", "name": "echo", "args": {}}]

    truncated = app_mod._parse_claude(
        {"stop_reason": "max_tokens", "content": [{"type": "text", "text": "partial ans"}]}
    )
    assert (truncated.text, truncated.finish_reason) == ("partial ans", "max_tokens")


@pytest.mark.parametrize(
    "data",
    [
        {"stop_reason": "refusal"},
        {"stop_reason": "refusal", "content": [{"type": "text", "text": "hi"}]},
        {"stop_reason": "refusal", "content": [{"type": "tool_use", "id": "c1", "name": "echo", "input": {}}]},
    ],
)
def test_parse_claude_refusal_wins_over_content(app_mod, data):
    with pytest.raises(app_mod.ProviderRefusal, match="provider refused"):
        app_mod._parse_claude(data)


@pytest.mark.parametrize(
    "data",
    [
        {},  # no content key at all
        {"content": None},
        {"content": "hi"},
        {"content": []},
        {"content": [{"type": "thinking", "thinking": "only thinking"}]},
        {"content": [{"type": "text", "text": 123}]},
        {"content": [{"type": "text"}]},
        {"content": [{"type": "unknown", "text": "hi"}]},
        {"content": [None, 42]},
    ],
)
def test_parse_claude_malformed(app_mod, data):
    with pytest.raises(app_mod.ProviderError, match="malformed provider response") as excinfo:
        app_mod._parse_claude(data)
    assert type(excinfo.value) is app_mod.ProviderError


def test_parse_claude_junk_usage_input_and_stop_reason(app_mod):
    reply = app_mod._parse_claude(
        {
            "stop_reason": 7,
            "content": [{"type": "tool_use", "id": 5, "name": 6, "input": "{bad json"}],
            "usage": {
                "input_tokens": False,
                "output_tokens": 3.0,
                "cache_read_input_tokens": -2,
                "cache_creation_input_tokens": "1",
            },
        }
    )
    assert reply.usage == {"output_tokens": 3}
    assert reply.finish_reason is None
    assert reply.tool_calls == [{"id": None, "name": "", "args": {}}]

    no_usage = app_mod._parse_claude({"content": [{"type": "text", "text": "ok"}], "usage": "junk"})
    assert no_usage.usage == {} and no_usage.finish_reason is None


# ---------------------------------------------------------------- _parse_ollama
def test_parse_ollama_text_thinking_calls_and_usage(app_mod):
    reply = app_mod._parse_ollama(
        {
            "message": {
                "role": "assistant",
                "content": "Hello",
                "thinking": "secret reasoning",
                "tool_calls": [
                    {"id": "o1", "function": {"name": "echo", "arguments": {"text": "hi"}}},
                    {"function": {"name": "get_time", "arguments": '{"tz": "UTC"}'}},
                ],
            },
            "done_reason": "stop",
            "prompt_eval_count": 12,
            "eval_count": 6,
        }
    )
    assert reply == app_mod._ProviderReply(
        text="Hello",
        usage={"input_tokens": 12, "output_tokens": 6},
        tool_calls=[
            {"id": "o1", "name": "echo", "args": {"text": "hi"}},
            {"id": None, "name": "get_time", "args": {"tz": "UTC"}},
        ],
        finish_reason="stop",
    )


def test_parse_ollama_tool_only_and_truncation(app_mod):
    tool_only = app_mod._parse_ollama(
        {"message": {"content": "", "tool_calls": [{"function": {"name": "echo", "arguments": {"text": "hi"}}}]}}
    )
    assert tool_only.text == ""
    assert tool_only.tool_calls == [{"id": None, "name": "echo", "args": {"text": "hi"}}]
    assert tool_only.finish_reason is None

    truncated = app_mod._parse_ollama({"message": {"content": "partial ans"}, "done_reason": "length"})
    assert (truncated.text, truncated.finish_reason) == ("partial ans", "length")


def test_parse_ollama_junk_tool_calls_are_filtered(app_mod):
    reply = app_mod._parse_ollama(
        {
            "message": {
                "content": "ok",
                "tool_calls": [
                    "not-a-dict",
                    {"function": "echo"},
                    {"function": {}},
                    {"function": {"name": ""}},
                    {"function": {"name": None}},
                    {"id": "o9", "function": {"name": "echo", "arguments": "{bad"}},
                ],
            }
        }
    )
    assert reply.tool_calls == [{"id": "o9", "name": "echo", "args": {}}]

    not_a_list = app_mod._parse_ollama({"message": {"content": "ok", "tool_calls": {"function": {"name": "echo"}}}})
    assert not_a_list.tool_calls == []


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"error": "model not found"},
        {"message": None},
        {"message": "hi"},
        {"message": []},
        {"message": {}},
        {"message": {"content": None}},
        {"message": {"content": 123}},
        {"message": {"thinking": "only thinking"}},
        {"message": {"content": "", "tool_calls": [{"function": {"name": ""}}]}},
    ],
)
def test_parse_ollama_malformed(app_mod, data):
    with pytest.raises(app_mod.ProviderError, match="malformed provider response") as excinfo:
        app_mod._parse_ollama(data)
    assert type(excinfo.value) is app_mod.ProviderError


def test_parse_ollama_junk_usage_and_nonstring_name(app_mod):
    reply = app_mod._parse_ollama(
        {
            "message": {"content": "ok", "tool_calls": [{"id": 5, "function": {"name": 6, "arguments": {}}}]},
            "done_reason": 7,
            "prompt_eval_count": True,
            "eval_count": 4.0,
        }
    )
    assert reply.usage == {"output_tokens": 4}
    assert reply.finish_reason is None
    # A truthy non-string name passes the filter, then _text() empties it.
    assert reply.tool_calls == [{"id": None, "name": "", "args": {}}]


# ---------------------------------------------------------------- _parse_openai
def test_parse_openai_text_calls_and_usage_details(app_mod):
    reply = app_mod._parse_openai(
        {
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": "Hello",
                        "tool_calls": [
                            {
                                "id": "call-1",
                                "type": "function",
                                "function": {"name": "echo", "arguments": '{"text": "hi"}'},
                            },
                            {"type": "function", "function": {"name": "get_time", "arguments": {"tz": "UTC"}}},
                        ],
                    },
                }
            ],
            "usage": {
                "prompt_tokens": 13,
                "completion_tokens": 7,
                "prompt_tokens_details": {"cached_tokens": 4},
                "completion_tokens_details": {"reasoning_tokens": 3},
            },
        }
    )
    assert reply == app_mod._ProviderReply(
        text="Hello",
        usage={"input_tokens": 13, "output_tokens": 7, "cache_read_tokens": 4, "reasoning_tokens": 3},
        tool_calls=[
            {"id": "call-1", "name": "echo", "args": {"text": "hi"}},
            {"id": None, "name": "get_time", "args": {"tz": "UTC"}},
        ],
        finish_reason="tool_calls",
    )


def test_parse_openai_tool_only_truncation_and_usage_aliases(app_mod):
    tool_only = app_mod._parse_openai(
        {
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "content": None,
                        "tool_calls": [{"id": "call-1", "function": {"name": "echo", "arguments": '{"text": "hi"}'}}],
                    },
                }
            ],
            "usage": {"input_tokens": 5, "output_tokens": 2},
        }
    )
    assert tool_only.text == ""
    assert tool_only.usage == {"input_tokens": 5, "output_tokens": 2}

    truncated = app_mod._parse_openai({"choices": [{"finish_reason": "length", "message": {"content": "partial ans"}}]})
    assert (truncated.text, truncated.finish_reason) == ("partial ans", "length")

    # When both spellings arrive, input/output_tokens overwrite prompt/completion.
    both = app_mod._parse_openai(
        {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "input_tokens": 9, "output_tokens": 8},
        }
    )
    assert both.usage == {"input_tokens": 9, "output_tokens": 8}


@pytest.mark.parametrize(
    "choice",
    [
        {"finish_reason": "content_filter", "message": {"content": "hi"}},
        {"finish_reason": "stop", "message": {"content": None, "refusal": "I cannot"}},
        {
            "finish_reason": "tool_calls",
            "message": {"refusal": "no", "tool_calls": [{"function": {"name": "echo", "arguments": "{}"}}]},
        },
    ],
)
def test_parse_openai_refusal_and_content_filter(app_mod, choice):
    with pytest.raises(app_mod.ProviderRefusal, match="provider refused"):
        app_mod._parse_openai({"choices": [choice]})


@pytest.mark.parametrize("refusal", ["", None, False])
def test_parse_openai_empty_refusal_is_not_refusal(app_mod, refusal):
    reply = app_mod._parse_openai({"choices": [{"message": {"content": "ok", "refusal": refusal}}]})
    assert reply.text == "ok" and reply.finish_reason is None


def test_parse_openai_junk_tool_calls_are_filtered(app_mod):
    reply = app_mod._parse_openai(
        {
            "choices": [
                {
                    "message": {
                        "content": "ok",
                        "tool_calls": [
                            "not-a-dict",
                            {"function": "echo"},
                            {"function": {}},
                            {"function": {"name": ""}},
                            {"id": "c9", "function": {"name": "echo", "arguments": "[1]"}},
                        ],
                    }
                }
            ]
        }
    )
    assert reply.tool_calls == [{"id": "c9", "name": "echo", "args": {}}]

    not_a_list = app_mod._parse_openai(
        {"choices": [{"message": {"content": "ok", "tool_calls": {"function": {"name": "echo"}}}}]}
    )
    assert not_a_list.tool_calls == []


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"choices": None},
        {"choices": "x"},
        {"choices": []},
        {"choices": [None]},
        {"choices": ["x"]},
        {"choices": [{}]},
        {"choices": [{"message": None}]},
        {"choices": [{"message": "hi"}]},
        {"choices": [{"message": {"content": None}}]},
        {"choices": [{"message": {"content": 123}}]},
        {"choices": [{"message": {"content": [{"type": "text", "text": "hi"}]}}]},
        {"choices": [{"message": {"content": "", "tool_calls": [{"function": {"name": ""}}]}}]},
    ],
)
def test_parse_openai_malformed(app_mod, data):
    with pytest.raises(app_mod.ProviderError, match="malformed provider response") as excinfo:
        app_mod._parse_openai(data)
    assert type(excinfo.value) is app_mod.ProviderError


def test_parse_openai_junk_usage_details_and_nonstring_name(app_mod):
    reply = app_mod._parse_openai(
        {
            "choices": [
                {
                    "finish_reason": 7,
                    "message": {"content": "ok", "tool_calls": [{"id": 5, "function": {"name": 6, "arguments": "{}"}}]},
                }
            ],
            "usage": {
                "prompt_tokens": True,
                "completion_tokens": -1,
                "prompt_tokens_details": {"cached_tokens": "4"},
                "completion_tokens_details": "junk",
            },
        }
    )
    assert reply.usage == {}
    assert reply.finish_reason is None
    assert reply.tool_calls == [{"id": None, "name": "", "args": {}}]

    no_usage = app_mod._parse_openai({"choices": [{"message": {"content": "ok"}}], "usage": "junk"})
    assert no_usage.usage == {}


# ------------------------------------------------------------ _mock_structured
@pytest.mark.parametrize(
    "schema,expected",
    [
        (
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "age": {"type": "integer"},
                    "score": {"type": "number"},
                    "admin": {"type": "boolean"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "nested": {"type": "object", "properties": {"flag": {"type": "boolean"}}},
                    "anything": {"type": "unknown"},
                    "plain": {},
                },
            },
            {
                "name": "seed",
                "age": 0,
                "score": 0,
                "admin": True,
                "tags": [],
                "nested": {"flag": True},
                "anything": "seed",
                "plain": "seed",
            },
        ),
        ({"properties": {"a": {"type": "integer"}}}, {"a": 0}),  # no type, has properties
        ({"type": "object"}, {}),
        ({"type": "object", "properties": "junk"}, {}),
        ({"type": "object", "properties": {"a": "junk"}}, {"a": "seed"}),
        ({"type": "array", "items": {"type": "object", "properties": {"a": {"type": "string"}}}}, []),
        ({"type": "integer", "minimum": 5, "enum": [5, 6]}, 5),
        ({"type": "number"}, 0),
        ({"type": "boolean", "default": False}, True),
        ({"type": "string", "enum": ["a"]}, "a"),
        ({"type": "null"}, "seed"),
        ({}, "seed"),
        ("junk", "seed"),
        (["junk"], "seed"),
        (None, "seed"),
        (42, "seed"),
    ],
)
def test_mock_structured_shapes(app_mod, schema, expected):
    assert json.loads(app_mod._mock_structured(schema, "seed")) == expected


def test_mock_structured_exact_json_text(app_mod):
    schema = {"type": "object", "properties": {"answer": {"type": "string"}, "count": {"type": "integer"}}}
    assert app_mod._mock_structured(schema, "hi there") == ('{"answer": "hi there", "count": 0}')


def test_mock_reply_structured_with_echo_tool_event(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "mock")
    result = app_mod.run_agent("ping", "sys", output_schema=SCHEMA, tools=["echo"])
    assert result.output == '{"answer": "Mock tool echo result: ping"}'
    assert result.structured_output == {"answer": "Mock tool echo result: ping"}
    assert result.tool_events == [{"name": "echo", "args": {"text": "ping"}, "status": "ok", "result": "ping"}]
    assert result.provider == "mock" and result.finish_reason == "stop"
    assert result.usage == {"input_tokens": 1, "output_tokens": 6}


def test_mock_reply_structured_with_denied_tool_event(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "mock")
    result = app_mod.run_agent("file.txt", "sys", output_schema=SCHEMA, tools=["demo_delete"])
    assert result.structured_output == {"answer": "Mock tool demo_delete denied: approval required"}
    assert result.tool_events == [
        {"name": "demo_delete", "args": {"target": "file.txt"}, "status": "denied", "result": "approval required"}
    ]


def test_mock_reply_no_tool_history_and_string_schema(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "mock")
    history = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]
    result = app_mod.run_agent("again", "sys", history, output_schema={"type": "string"})
    assert result.structured_output == ("Mock agent received: again (remembered 1 prior turns)")
    assert result.tool_events == []


def test_mock_reply_unknown_custom_tool_event(app_mod):
    result = app_mod._mock_reply("ping", [], [make_tool(app_mod, "custom")], None, None)
    assert result.output == "Mock tool custom result: unknown tool"
    assert result.tool_events == [{"name": "custom", "args": {}, "status": "error", "result": "unknown tool"}]


# ------------------------------------------- full tool round per provider (fake)
TOOL_ROUNDS = {
    "gemini": (
        {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {
                        "parts": [{"functionCall": {"id": "call-1", "name": "echo", "args": {"text": "ping"}}}]
                    },
                }
            ],
            "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 1},
        },
        {
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "done"}]}}],
            "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 2},
        },
        "contents",
        [
            {"role": "model", "parts": [{"functionCall": {"name": "echo", "args": {"text": "ping"}}}]},
            {"role": "user", "parts": [{"functionResponse": {"name": "echo", "response": {"result": "ping"}}}]},
        ],
        "stop",
    ),
    "claude": (
        {
            "stop_reason": "tool_use",
            "content": [{"type": "tool_use", "id": "call-1", "name": "echo", "input": {"text": "ping"}}],
            "usage": {"input_tokens": 3, "output_tokens": 1},
        },
        {
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": "done"}],
            "usage": {"input_tokens": 5, "output_tokens": 2},
        },
        "messages",
        [
            {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "call-1", "name": "echo", "input": {"text": "ping"}}],
            },
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call-1", "content": "ping"}]},
        ],
        "stop",
    ),
    "ollama": (
        {
            "message": {
                "content": "",
                "tool_calls": [{"id": "call-1", "function": {"name": "echo", "arguments": {"text": "ping"}}}],
            },
            "done_reason": "stop",
            "prompt_eval_count": 3,
            "eval_count": 1,
        },
        {"message": {"content": "done"}, "done_reason": "stop", "prompt_eval_count": 5, "eval_count": 2},
        "messages",
        [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"type": "function", "id": "call-1", "function": {"name": "echo", "arguments": {"text": "ping"}}}
                ],
            },
            {"role": "tool", "content": "ping", "tool_name": "echo"},
        ],
        "stop",
    ),
    "openai_compatible": (
        {
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call-1",
                                "type": "function",
                                "function": {"name": "echo", "arguments": '{"text": "ping"}'},
                            }
                        ],
                    },
                }
            ],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1},
        },
        {
            "choices": [{"finish_reason": "stop", "message": {"content": "done"}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2},
        },
        "messages",
        [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"type": "function", "id": "call-1", "function": {"name": "echo", "arguments": '{"text": "ping"}'}}
                ],
            },
            {"role": "tool", "content": "ping", "tool_call_id": "call-1"},
        ],
        "stop",
    ),
}


@pytest.mark.parametrize("provider", sorted(TOOL_ROUNDS))
def test_full_tool_round_per_provider(app_mod, monkeypatch, provider):
    first, second, messages_key, expected_tail, finish = TOOL_ROUNDS[provider]
    monkeypatch.setenv("PROVIDER", provider)
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "claude-key")
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_COMPATIBLE_API_KEY", raising=False)
    payloads = iter([first, second])
    calls = []

    def fake_urlopen(request, timeout=None, **kwargs):
        calls.append(request)
        return FakeResponse(next(payloads))

    with patch.object(app_mod, "urlopen", fake_urlopen):
        result = app_mod.run_agent("ping", "sys", tools=["echo"])

    assert result.output == "done"
    assert result.provider == provider
    assert result.finish_reason == finish
    assert result.usage == {"input_tokens": 8, "output_tokens": 3}
    assert result.tool_events == [{"name": "echo", "args": {"text": "ping"}, "status": "ok", "result": "ping"}]
    assert len(calls) == 2
    second_body = json.loads(calls[1].data)
    assert second_body[messages_key][-2:] == expected_tail
    # The tool declaration rides along on both rounds.
    assert "tools" in json.loads(calls[0].data)
    assert "tools" in second_body


def test_run_agent_structured_valid_and_invalid_json(app_mod, monkeypatch):
    monkeypatch.setenv("PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    good = {"candidates": [{"content": {"parts": [{"text": '{"answer": "42"}'}]}}]}
    calls = []

    def fake_good(request, timeout=None, **kwargs):
        calls.append(request)
        return FakeResponse(good)

    with patch.object(app_mod, "urlopen", fake_good):
        result = app_mod.run_agent("q", "sys", output_schema=SCHEMA)
    assert result.structured_output == {"answer": "42"}
    assert json.loads(calls[0].data)["generationConfig"]["responseSchema"] == SCHEMA

    bad = {"candidates": [{"content": {"parts": [{"text": "not json"}]}}]}
    with patch.object(app_mod, "urlopen", lambda request, timeout=None, **kw: FakeResponse(bad)):
        with pytest.raises(app_mod.StructuredOutputError, match="provider returned invalid structured output"):
            app_mod.run_agent("q", "sys", output_schema=SCHEMA)
