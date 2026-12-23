"""Coverage: stream parsers (_parse_sse_lines / per-provider event mappers)
and stream_agent (mock, capped, ollama, deadline, mid-stream errors).

Exact event sequences are asserted throughout: order, type, text, done,
usage and tool_event payloads. Thinking/refusal/tool-arg content must never
surface as answer text.
"""

import json
import time
from unittest.mock import patch
from urllib.error import HTTPError

import pytest
from conftest import fake_stream


def ev(text="", done=False, type_="text", usage=None, tool_event=None):
    event = {"text": text, "done": done, "type": type_}
    if usage:
        event["usage"] = usage
    if tool_event:
        event["tool_event"] = tool_event
    return event


def sse(payload):
    if isinstance(payload, (bytes, str)):
        data = payload.decode() if isinstance(payload, bytes) else payload
    else:
        data = json.dumps(payload)
    return f"data: {data}\n\n".encode()


def configure(monkeypatch, provider):
    monkeypatch.setenv("PROVIDER", provider)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
    monkeypatch.setenv("GEMINI_API_KEY", "key")
    monkeypatch.setenv("BASE_URL", "https://example.com/v1")
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    monkeypatch.delenv("MAX_OUTPUT_CHARS", raising=False)


def collect(app_mod, monkeypatch, provider, lines, **kwargs):
    configure(monkeypatch, provider)
    with patch.object(app_mod, "urlopen", fake_stream(lines)):
        return list(app_mod.stream_agent("question", "system", **kwargs))


class _Stream:
    """urlopen response whose iteration is a caller-supplied generator."""

    def __init__(self, gen):
        self._gen = gen

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return self._gen


# ------------------------------------------------------------- _parse_sse_lines
def test_sse_ignores_non_data_lines_and_accepts_str_and_bytearray(app_mod):
    lines = [
        b"",
        b"\n",
        b": keep-alive\n",
        b"event: message_start\n",
        b"id: 42\n",
        b"garbage without prefix\n",
        "data: " + json.dumps({"type": "content_block_delta", "delta": {"text": "str"}}),
        bytearray(sse({"type": "content_block_delta", "delta": {"text": "bytes"}})),
        b'data:{"type":"content_block_delta","delta":{"text":"nospace"}}\n',
        b'   data: {"type": "message_stop"}   \n',
    ]
    assert list(app_mod._parse_sse_lines(iter(lines), "claude")) == [
        ev("str"),
        ev("bytes"),
        ev("nospace"),
        ev(done=True),
    ]


def test_sse_done_marker_then_further_data_still_parsed(app_mod):
    # Data after [DONE] is still parsed, but a second [DONE] is not re-emitted.
    lines = [b"data: [DONE]\n\n", sse({"choices": [{"delta": {"content": "after"}}]}), b"data:   [DONE]  \n\n"]
    assert list(app_mod._parse_sse_lines(iter(lines), "openai_compatible")) == [
        ev(done=True),
        ev("after"),
    ]


@pytest.mark.parametrize(
    "raw",
    [
        b"data: {not json\n",
        b"data: \n",
        b"data: [1, 2]\n",
        b'data: "text"\n',
        b"data: 42\n",
        b"data: null\n",
        b"data: true\n",
        b"data: [done]\n",
    ],
)
def test_sse_malformed_or_non_dict_payload_is_error_event_then_recovers(app_mod, raw):
    lines = [raw, sse({"type": "content_block_delta", "delta": {"text": "ok"}})]
    assert list(app_mod._parse_sse_lines(iter(lines), "claude")) == [
        ev(type_="error"),
        ev("ok"),
    ]


def test_sse_invalid_utf8_becomes_error_event_then_recovers(app_mod):
    lines = [b"data: {\xff\xfe}\n", sse({"type": "message_stop"})]
    assert list(app_mod._parse_sse_lines(iter(lines), "claude")) == [
        ev(type_="error"),
        ev(done=True),
    ]


def test_sse_invalid_utf8_inside_json_string_is_replacement_char(app_mod):
    # decode("utf-8", "replace") keeps the JSON valid; text carries U+FFFD.
    lines = [b'data: {"type": "content_block_delta", "delta": {"text": "a\xffb"}}\n']
    assert list(app_mod._parse_sse_lines(iter(lines), "claude")) == [ev("a\ufffdb")]


def test_sse_empty_stream_yields_nothing_no_synthesized_done(app_mod):
    assert list(app_mod._parse_sse_lines(iter([]), "claude")) == []
    assert list(app_mod._parse_sse_lines(iter([b": ping\n", b"\n"]), "gemini")) == []


@pytest.mark.parametrize(
    "provider,expected",
    [
        ("claude", [ev(type_="error")]),
        ("gemini", []),
        ("openai_compatible", []),
        ("anything-else", []),  # unknown provider falls through to OpenAI shape
    ],
)
def test_sse_dispatches_by_provider(app_mod, provider, expected):
    assert list(app_mod._parse_sse_lines(iter([sse({"type": "error"})]), provider)) == expected


# ------------------------------------------------------------------- claude
def test_claude_thinking_delta_never_emitted_as_text(app_mod):
    payload = {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "secret reasoning"}}
    assert list(app_mod._claude_stream_events(payload)) == [ev(type_="thinking")]


def test_claude_input_json_delta_is_tool_arg_fragment(app_mod):
    payload = {"type": "content_block_delta", "delta": {"type": "input_json_delta", "partial_json": '{"x": 1'}}
    assert list(app_mod._claude_stream_events(payload)) == [
        ev(type_="tool_call", tool_event={"name": "", "status": "streaming", "args_fragment": '{"x": 1'}),
    ]
    missing = {"type": "content_block_delta", "delta": {"type": "input_json_delta"}}
    assert list(app_mod._claude_stream_events(missing)) == [
        ev(type_="tool_call", tool_event={"name": "", "status": "streaming", "args_fragment": ""}),
    ]


@pytest.mark.parametrize(
    "payload",
    [
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": ""}},
        {"type": "content_block_delta", "delta": {"type": "text_delta"}},
        {"type": "content_block_delta", "delta": {"text": 42}},
        {"type": "content_block_delta", "delta": "not-a-dict"},
        {"type": "content_block_delta"},
        {"type": "content_block_delta", "delta": {"type": "signature_delta", "signature": "s"}},
    ],
)
def test_claude_delta_without_text_yields_nothing(app_mod, payload):
    assert list(app_mod._claude_stream_events(payload)) == []


def test_claude_content_block_start_tool_thinking_and_other(app_mod):
    tool = {"type": "content_block_start", "content_block": {"type": "tool_use", "name": "echo", "id": "toolu_1"}}
    assert list(app_mod._claude_stream_events(tool)) == [
        ev(type_="tool_call", tool_event={"name": "echo", "status": "streaming", "id": "toolu_1"}),
    ]
    bare_tool = {"type": "content_block_start", "content_block": {"type": "tool_use"}}
    assert list(app_mod._claude_stream_events(bare_tool)) == [
        ev(type_="tool_call", tool_event={"name": "", "status": "streaming", "id": ""}),
    ]
    thinking = {"type": "content_block_start", "content_block": {"type": "thinking", "thinking": "hidden"}}
    assert list(app_mod._claude_stream_events(thinking)) == [ev(type_="thinking")]
    for block in ({"type": "text", "text": "hi"}, {"type": "redacted_thinking"}, {}, None):
        payload = {"type": "content_block_start", "content_block": block}
        assert list(app_mod._claude_stream_events(payload)) == []


def test_claude_message_start_usage_with_cache_mapping(app_mod):
    payload = {
        "type": "message_start",
        "message": {
            "usage": {
                "input_tokens": 10,
                "cache_read_input_tokens": 3,
                "cache_creation_input_tokens": 2,
                "output_tokens": 1,
            }
        },
    }
    assert list(app_mod._claude_stream_events(payload)) == [
        ev(type_="usage", usage={"input_tokens": 10, "cache_read_tokens": 3, "cache_creation_tokens": 2}),
    ]


@pytest.mark.parametrize(
    "payload",
    [
        {"type": "message_start", "message": {"usage": {}}},
        {"type": "message_start", "message": {}},
        {"type": "message_start"},
        {"type": "message_start", "message": "nope"},
        {"type": "message_start", "message": {"usage": {"input_tokens": True}}},
        {"type": "message_start", "message": {"usage": {"input_tokens": -5}}},
        {"type": "message_start", "message": {"usage": {"input_tokens": "9"}}},
    ],
)
def test_claude_message_start_without_clean_usage_yields_nothing(app_mod, payload):
    assert list(app_mod._claude_stream_events(payload)) == []


def test_claude_message_delta_refusal_and_usage_combinations(app_mod):
    both = {"type": "message_delta", "delta": {"stop_reason": "refusal"}, "usage": {"output_tokens": 7}}
    assert list(app_mod._claude_stream_events(both)) == [
        ev(type_="refusal"),
        ev(type_="usage", usage={"output_tokens": 7}),
    ]
    refusal_only = {"type": "message_delta", "delta": {"stop_reason": "refusal"}}
    assert list(app_mod._claude_stream_events(refusal_only)) == [ev(type_="refusal")]
    usage_only = {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2.0}}
    assert list(app_mod._claude_stream_events(usage_only)) == [
        ev(type_="usage", usage={"output_tokens": 2}),
    ]
    neither = {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}, "usage": {"output_tokens": -1}}
    assert list(app_mod._claude_stream_events(neither)) == []


@pytest.mark.parametrize(
    "payload,expected",
    [
        ({"type": "message_stop"}, [ev(done=True)]),
        ({"type": "error", "error": {"type": "overloaded", "message": "slow down"}}, [ev(type_="error")]),
        ({"type": "ping"}, []),
        ({"type": "content_block_stop", "index": 0}, []),
        ({"type": "unknown_future_event"}, []),
        ({}, []),
    ],
)
def test_claude_terminal_error_and_unknown_events(app_mod, payload, expected):
    assert list(app_mod._claude_stream_events(payload)) == expected


def test_claude_full_stream_exact_sequence(app_mod, monkeypatch):
    lines = [
        sse({"type": "message_start", "message": {"usage": {"input_tokens": 4}}}),
        sse({"type": "content_block_start", "content_block": {"type": "thinking"}}),
        sse({"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "hmm"}}),
        sse({"type": "content_block_start", "content_block": {"type": "tool_use", "name": "echo", "id": "t1"}}),
        sse({"type": "content_block_delta", "delta": {"type": "input_json_delta", "partial_json": '{"text": "hi"}'}}),
        sse({"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hello"}}),
        sse({"type": "error", "error": {"message": "mid-stream blip"}}),
        sse({"type": "content_block_delta", "delta": {"text": " again"}}),
        sse({"type": "message_delta", "delta": {"stop_reason": "refusal"}, "usage": {"output_tokens": 9}}),
        sse({"type": "message_stop"}),
    ]
    assert collect(app_mod, monkeypatch, "claude", lines) == [
        ev(type_="usage", usage={"input_tokens": 4}),
        ev(type_="thinking"),
        ev(type_="thinking"),
        ev(type_="tool_call", tool_event={"name": "echo", "status": "streaming", "id": "t1"}),
        ev(type_="tool_call", tool_event={"name": "", "status": "streaming", "args_fragment": '{"text": "hi"}'}),
        ev("Hello"),
        ev(type_="error"),
        ev(" again"),
        ev(type_="refusal"),
        ev(type_="usage", usage={"output_tokens": 9}),
        ev(done=True),
    ]


# ------------------------------------------------------------------- gemini
def test_gemini_prompt_feedback_block_is_refusal_and_discards_rest(app_mod):
    payload = {
        "promptFeedback": {"blockReason": "SAFETY"},
        "candidates": [{"content": {"parts": [{"text": "must not appear"}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 5},
    }
    assert list(app_mod._gemini_stream_events(payload)) == [ev(type_="refusal")]


def test_gemini_empty_block_reason_proceeds_normally(app_mod):
    payload = {"promptFeedback": {"blockReason": ""}, "candidates": [{"content": {"parts": [{"text": "hi"}]}}]}
    assert list(app_mod._gemini_stream_events(payload)) == [ev("hi")]


def test_gemini_mixed_parts_exact_sequence(app_mod):
    payload = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        "not-a-dict",
                        42,
                        {"thought": True, "text": "hidden reasoning"},
                        {"functionCall": {"name": "echo", "args": {"text": "hi"}}},
                        {"text": "visible"},
                        {"text": ""},
                        {"inlineData": {"mimeType": "image/png"}},
                        {},
                    ]
                }
            }
        ]
    }
    assert list(app_mod._gemini_stream_events(payload)) == [
        ev(type_="thinking"),
        ev(type_="tool_call", tool_event={"name": "echo", "status": "streaming", "args": {"text": "hi"}}),
        ev("visible"),
    ]


@pytest.mark.parametrize(
    "call,expected_args",
    [
        ({"name": "echo", "args": {"a": 1}}, {"a": 1}),
        ({"name": "echo", "args": '{"a": 1}'}, {"a": 1}),
        ({"name": "echo", "args": "not json"}, {}),
        ({"name": "echo", "args": [1, 2]}, {}),
        ({"name": "echo"}, {}),
        ({}, {}),
    ],
)
def test_gemini_function_call_arg_parsing(app_mod, call, expected_args):
    payload = {"candidates": [{"content": {"parts": [{"functionCall": call}]}}]}
    assert list(app_mod._gemini_stream_events(payload)) == [
        ev(type_="tool_call", tool_event={"name": call.get("name", ""), "status": "streaming", "args": expected_args}),
    ]


def test_gemini_non_dict_function_call_falls_through_to_text(app_mod):
    payload = {"candidates": [{"content": {"parts": [{"functionCall": "echo", "text": "fallback"}]}}]}
    assert list(app_mod._gemini_stream_events(payload)) == [ev("fallback")]


def test_gemini_usage_full_mapping_and_stop_done(app_mod):
    payload = {
        "candidates": [{"content": {"parts": [{"text": "done soon"}]}, "finishReason": "STOP"}],
        "usageMetadata": {
            "promptTokenCount": 11,
            "candidatesTokenCount": 6,
            "thoughtsTokenCount": 4,
            "cachedContentTokenCount": 2,
            "totalTokenCount": 21,
        },
    }
    assert list(app_mod._gemini_stream_events(payload)) == [
        ev("done soon"),
        ev(
            type_="usage", usage={"input_tokens": 11, "output_tokens": 6, "reasoning_tokens": 4, "cache_read_tokens": 2}
        ),
        ev(done=True),
    ]


@pytest.mark.parametrize("finish", ["SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"])
def test_gemini_blocked_finish_reason_is_refusal_without_done(app_mod, finish):
    payload = {
        "candidates": [{"content": {"parts": [{"text": "partial"}]}, "finishReason": finish}],
        "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1},
    }
    assert list(app_mod._gemini_stream_events(payload)) == [
        ev("partial"),
        ev(type_="usage", usage={"input_tokens": 1, "output_tokens": 1}),
        ev(type_="refusal"),
    ]


@pytest.mark.parametrize(
    "payload,expected",
    [
        ({"candidates": [{"finishReason": "MAX_TOKENS"}]}, [ev(done=True)]),
        ({"candidates": [{"content": {"parts": [{"text": "x"}]}}]}, [ev("x")]),
        ({"usageMetadata": {"promptTokenCount": 3}}, [ev(type_="usage", usage={"input_tokens": 3})]),
        ({"candidates": [], "usageMetadata": {"promptTokenCount": "junk"}}, []),
        ({"candidates": "nope"}, []),
        ({"candidates": ["nope"]}, []),
        ({"candidates": [{"content": "nope", "finishReason": "STOP"}]}, [ev(done=True)]),
        ({"candidates": [{"content": {"parts": "nope"}}]}, []),
        ({}, []),
    ],
)
def test_gemini_finish_and_shape_edge_cases(app_mod, payload, expected):
    assert list(app_mod._gemini_stream_events(payload)) == expected


def test_gemini_full_stream_exact_sequence(app_mod, monkeypatch):
    lines = [
        sse({"candidates": [{"content": {"parts": [{"thought": True, "text": "thinking"}, {"text": "Hi"}]}}]}),
        sse({"candidates": [{"content": {"parts": [{"functionCall": {"name": "echo", "args": {"text": "yo"}}}]}}]}),
        b"data: {broken\n",
        sse(
            {
                "candidates": [{"finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 1},
            }
        ),
    ]
    assert collect(app_mod, monkeypatch, "gemini", lines) == [
        ev(type_="thinking"),
        ev("Hi"),
        ev(type_="tool_call", tool_event={"name": "echo", "status": "streaming", "args": {"text": "yo"}}),
        ev(type_="error"),
        ev(type_="usage", usage={"input_tokens": 3, "output_tokens": 1}),
        ev(done=True),
    ]


# ------------------------------------------------------------------- openai
def test_openai_all_delta_kinds_exact_order(app_mod):
    payload = {
        "choices": [
            {
                "delta": {
                    "refusal": "I cannot",
                    "reasoning_content": "hidden",
                    "tool_calls": [{"id": "call_1", "function": {"name": "echo", "arguments": '{"text": "hi"}'}}],
                    "content": "visible",
                },
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 8, "completion_tokens": 5, "completion_tokens_details": {"reasoning_tokens": 3}},
    }
    assert list(app_mod._openai_stream_events(payload)) == [
        ev(type_="refusal"),
        ev(type_="thinking"),
        ev(
            type_="tool_call",
            tool_event={"name": "echo", "status": "streaming", "id": "call_1", "args_fragment": '{"text": "hi"}'},
        ),
        ev("visible"),
        ev(type_="usage", usage={"input_tokens": 8, "output_tokens": 5, "reasoning_tokens": 3}),
        ev(done=True),
    ]


@pytest.mark.parametrize(
    "delta,expected",
    [
        ({"reasoning": "hidden"}, [ev(type_="thinking")]),
        ({"refusal": "", "reasoning": "", "reasoning_content": ""}, []),
        ({"refusal": "no"}, [ev(type_="refusal")]),
        ({"content": ""}, []),
        ({"content": None}, []),
        ({"content": 123}, []),
        ({}, []),
    ],
)
def test_openai_delta_edge_cases(app_mod, delta, expected):
    assert list(app_mod._openai_stream_events({"choices": [{"delta": delta}]})) == expected


def test_openai_tool_call_shape_variants(app_mod):
    payload = {
        "choices": [
            {
                "delta": {
                    "tool_calls": [
                        {"id": "a", "function": {"name": "echo", "arguments": "{}"}},
                        {"function": {"name": "get_time"}},
                        {"id": "c"},
                        "not-a-dict",
                        {"id": "e", "function": "not-a-dict"},
                    ]
                }
            }
        ]
    }
    assert list(app_mod._openai_stream_events(payload)) == [
        ev(type_="tool_call", tool_event={"name": "echo", "status": "streaming", "id": "a", "args_fragment": "{}"}),
        ev(type_="tool_call", tool_event={"name": "get_time", "status": "streaming", "id": "", "args_fragment": ""}),
        ev(type_="tool_call", tool_event={"name": "", "status": "streaming", "id": "c", "args_fragment": ""}),
        ev(type_="tool_call", tool_event={"name": "", "status": "streaming", "id": "", "args_fragment": ""}),
        ev(type_="tool_call", tool_event={"name": "", "status": "streaming", "id": "e", "args_fragment": ""}),
    ]


def test_openai_usage_only_chunk_and_empty_content(app_mod):
    usage_only = {"choices": [], "usage": {"prompt_tokens": 4, "completion_tokens": 2}}
    assert list(app_mod._openai_stream_events(usage_only)) == [
        ev(type_="usage", usage={"input_tokens": 4, "output_tokens": 2}),
    ]
    empty_content = {
        "choices": [{"delta": {"content": ""}, "finish_reason": "length"}],
        "usage": {"input_tokens": 1, "output_tokens": 9},
    }
    assert list(app_mod._openai_stream_events(empty_content)) == [
        ev(type_="usage", usage={"input_tokens": 1, "output_tokens": 9}),
        ev(done=True),
    ]


def test_openai_content_filter_refusal_without_done(app_mod):
    payload = {"choices": [{"delta": {"content": "partial"}, "finish_reason": "content_filter"}]}
    assert list(app_mod._openai_stream_events(payload)) == [
        ev("partial"),
        ev(type_="refusal"),
    ]


def test_openai_refusal_delta_plus_content_filter_yields_two_refusals(app_mod):
    # Current behaviour: delta refusal and finish refusal are not deduped.
    payload = {"choices": [{"delta": {"refusal": "no"}, "finish_reason": "content_filter"}]}
    assert list(app_mod._openai_stream_events(payload)) == [
        ev(type_="refusal"),
        ev(type_="refusal"),
    ]


@pytest.mark.parametrize(
    "payload,expected",
    [
        ({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}, [ev(done=True)]),
        ({"choices": [{"delta": {}}]}, []),
        ({"choices": "nope", "usage": {"prompt_tokens": True, "completion_tokens": -1}}, []),
        ({"choices": [{"delta": "nope", "finish_reason": "stop"}]}, [ev(done=True)]),
        ({}, []),
    ],
)
def test_openai_finish_and_shape_edge_cases(app_mod, payload, expected):
    assert list(app_mod._openai_stream_events(payload)) == expected


def test_openai_full_stream_finish_then_done_marker_two_dones(app_mod, monkeypatch):
    # Current behaviour: finish_reason done and [DONE] done are both emitted.
    lines = [
        sse({"choices": [{"delta": {"reasoning_content": "h", "content": "Hi"}}]}),
        sse(
            {
                "choices": [{"delta": {"content": "!"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 4, "completion_tokens": 2},
            }
        ),
        b"data: [DONE]\n\n",
    ]
    assert collect(app_mod, monkeypatch, "openai_compatible", lines) == [
        ev(type_="thinking"),
        ev("Hi"),
        ev("!"),
        ev(type_="usage", usage={"input_tokens": 4, "output_tokens": 2}),
        ev(done=True),
        ev(done=True),
    ]


# ------------------------------------------------------------- stream_agent mock
def test_mock_stream_exact_word_sequence(app_mod, monkeypatch):
    configure(monkeypatch, "mock")
    assert list(app_mod.stream_agent("hello world", "system")) == [
        ev("Mock "),
        ev("agent "),
        ev("received: "),
        ev("hello "),
        ev("world"),
        ev(done=True, usage={"input_tokens": 2, "output_tokens": 5}),
    ]


def test_mock_stream_tool_call_event_before_text(app_mod, monkeypatch):
    configure(monkeypatch, "mock")
    assert list(app_mod.stream_agent("hi there", "system", tools=["echo"])) == [
        ev(
            type_="tool_call",
            tool_event={"name": "echo", "args": {"text": "hi there"}, "status": "ok", "result": "hi there"},
        ),
        ev("Mock "),
        ev("tool "),
        ev("echo "),
        ev("result: "),
        ev("hi "),
        ev("there"),
        ev(done=True, usage={"input_tokens": 2, "output_tokens": 6}),
    ]


def test_mock_stream_denied_tool_event(app_mod, monkeypatch):
    configure(monkeypatch, "mock")
    events = list(app_mod.stream_agent("hi", "system", tools=["demo_delete"]))
    assert events[0] == ev(
        type_="tool_call",
        tool_event={"name": "demo_delete", "args": {"target": "hi"}, "status": "denied", "result": "approval required"},
    )
    assert "".join(e["text"] for e in events) == "Mock tool demo_delete denied: approval required"
    assert events[-1] == ev(done=True, usage={"input_tokens": 1, "output_tokens": 6})


def test_mock_stream_past_deadline_raises_before_text(app_mod, monkeypatch):
    configure(monkeypatch, "mock")
    gen = app_mod.stream_agent("hello", "system", deadline=time.monotonic() - 1)
    with pytest.raises(app_mod.ProviderError, match="deadline"):
        next(gen)


def test_mock_stream_past_deadline_tool_event_then_raises(app_mod, monkeypatch):
    configure(monkeypatch, "mock")
    gen = app_mod.stream_agent("hi", "system", tools=["echo"], deadline=time.monotonic() - 1)
    assert next(gen)["type"] == "tool_call"
    with pytest.raises(app_mod.ProviderError, match="deadline"):
        next(gen)


def test_stream_unknown_tool_and_provider_raise(app_mod, monkeypatch):
    configure(monkeypatch, "mock")
    with pytest.raises(ValueError, match="unknown tool"):
        list(app_mod.stream_agent("hi", "system", tools=["nope"]))
    monkeypatch.setenv("PROVIDER", "nope")
    with pytest.raises(ValueError, match="Unsupported PROVIDER"):
        list(app_mod.stream_agent("hi", "system"))


# --------------------------------------------------------------------- caps
def test_cap_truncates_crossing_event_and_drops_later_text(app_mod, monkeypatch):
    configure(monkeypatch, "openai_compatible")
    monkeypatch.setenv("MAX_OUTPUT_CHARS", "100")
    lines = [
        sse({"choices": [{"delta": {"content": "a" * 60}}]}),
        sse({"choices": [{"delta": {"content": "b" * 60}}]}),
        sse({"choices": [{"delta": {"content": "c" * 60}}]}),
        sse({"choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 3}}),
        b"data: [DONE]\n\n",
    ]
    with patch.object(app_mod, "urlopen", fake_stream(lines)):
        events = list(app_mod.stream_agent("q", "system"))
    assert events == [
        ev("a" * 60),
        ev("b" * 40),
        ev(type_="usage", usage={"input_tokens": 1, "output_tokens": 3}),
        ev(done=True),
    ]


def test_cap_exact_boundary_then_non_text_events_still_pass(app_mod, monkeypatch):
    configure(monkeypatch, "claude")
    monkeypatch.setenv("MAX_OUTPUT_CHARS", "100")
    lines = [
        sse({"type": "content_block_delta", "delta": {"text": "x" * 100}}),
        sse({"type": "content_block_delta", "delta": {"text": "overflow"}}),
        sse({"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "h"}}),
        sse({"type": "error"}),
        sse({"type": "message_stop"}),
    ]
    with patch.object(app_mod, "urlopen", fake_stream(lines)):
        events = list(app_mod.stream_agent("q", "system"))
    assert events == [
        ev("x" * 100),
        ev(type_="thinking"),
        ev(type_="error"),
        ev(done=True),
    ]


def test_mock_cap_truncates_long_word_done_and_usage_survive(app_mod, monkeypatch):
    configure(monkeypatch, "mock")
    monkeypatch.setenv("MAX_OUTPUT_CHARS", "100")
    events = list(app_mod.stream_agent("a" * 200, "system"))
    # "Mock " + "agent " + "received: " = 21 chars, then 79 of the long word.
    assert events == [
        ev("Mock "),
        ev("agent "),
        ev("received: "),
        ev("a" * 79),
        ev(done=True, usage={"input_tokens": 1, "output_tokens": 4}),
    ]


def test_ollama_cap_truncates_done_event_text_but_keeps_done_and_usage(app_mod, monkeypatch):
    configure(monkeypatch, "ollama")
    monkeypatch.setenv("MAX_OUTPUT_CHARS", "100")
    lines = [
        json.dumps({"message": {"content": "a" * 90}, "done": False}).encode() + b"\n",
        json.dumps({"message": {"content": "b" * 20}, "done": True, "prompt_eval_count": 4, "eval_count": 2}).encode()
        + b"\n",
    ]
    with patch.object(app_mod, "urlopen", fake_stream(lines)):
        events = list(app_mod.stream_agent("q", "system"))
    assert events == [
        ev("a" * 90),
        ev("b" * 10, done=True, usage={"input_tokens": 4, "output_tokens": 2}),
    ]


def test_ollama_cap_already_reached_keeps_done_and_usage_event(app_mod, monkeypatch):
    # Regression: capped() used to discard the whole event at cap, losing
    # done+usage. Text is dropped; done and usage survive.
    configure(monkeypatch, "ollama")
    monkeypatch.setenv("MAX_OUTPUT_CHARS", "100")
    lines = [
        json.dumps({"message": {"content": "a" * 100}, "done": False}).encode() + b"\n",
        json.dumps({"message": {"content": "b"}, "done": True, "prompt_eval_count": 4, "eval_count": 2}).encode()
        + b"\n",
    ]
    with patch.object(app_mod, "urlopen", fake_stream(lines)):
        events = list(app_mod.stream_agent("q", "system"))
    assert events == [ev("a" * 100), ev("", done=True, usage={"input_tokens": 4, "output_tokens": 2})]


# ------------------------------------------------- deadline / provider errors
def test_sse_deadline_expiry_mid_stream_raises_after_prefix(app_mod, monkeypatch):
    def gen():
        yield sse({"choices": [{"delta": {"content": "first"}}]})
        time.sleep(0.3)
        yield sse({"choices": [{"delta": {"content": "second"}}]})

    configure(monkeypatch, "openai_compatible")
    seen = []
    with patch.object(app_mod, "urlopen", lambda req, timeout=None: _Stream(gen())):
        with pytest.raises(app_mod.ProviderError, match="deadline"):
            for event in app_mod.stream_agent("q", "system", deadline=time.monotonic() + 0.1):
                seen.append(event)
    assert seen == [ev("first")]


def test_sse_mid_stream_transport_error_propagates_raw(app_mod, monkeypatch):
    # Current behaviour: pre-response errors are wrapped in ProviderError,
    # but a transport failure while iterating propagates as raw OSError.
    def gen():
        yield sse({"type": "content_block_delta", "delta": {"text": "partial"}})
        raise OSError("connection reset by peer")

    configure(monkeypatch, "claude")
    seen = []
    with patch.object(app_mod, "urlopen", lambda req, timeout=None: _Stream(gen())):
        with pytest.raises(OSError, match="connection reset"):
            for event in app_mod.stream_agent("q", "system"):
                seen.append(event)
    assert seen == [ev("partial")]


@pytest.mark.parametrize("code,exc_type", [(500, "ProviderError"), (429, "ProviderRateLimit")])
def test_stream_http_error_before_first_event(app_mod, monkeypatch, code, exc_type):
    configure(monkeypatch, "claude")
    error = HTTPError("https://api.anthropic.com/v1/messages", code, "err", {"Retry-After": "7"}, None)
    with patch.object(app_mod, "urlopen", side_effect=error):
        with pytest.raises(getattr(app_mod, exc_type)):
            list(app_mod.stream_agent("q", "system"))


def test_stream_missing_api_key_fails_before_urlopen(app_mod, monkeypatch):
    configure(monkeypatch, "claude")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.delenv("CLAUDE_API_KEY", raising=False)
    with patch.object(app_mod, "urlopen") as mock_open:
        with pytest.raises(app_mod.ConfigError):
            list(app_mod.stream_agent("q", "system"))
    mock_open.assert_not_called()


def test_empty_provider_stream_ends_without_done(app_mod, monkeypatch):
    # Current behaviour: provider closing early yields no done/error event.
    assert collect(app_mod, monkeypatch, "claude", []) == []
    assert collect(app_mod, monkeypatch, "ollama", []) == []


# ------------------------------------------------------------------- ollama
def ollama_line(payload):
    return json.dumps(payload).encode() + b"\n"


def test_ollama_full_stream_exact_sequence(app_mod, monkeypatch):
    lines = [
        b"\n",
        b"   \n",
        ollama_line(
            {
                "message": {
                    "thinking": "hidden",
                    "content": "Hi",
                    "tool_calls": [{"function": {"name": "echo", "arguments": {"text": "yo"}}}],
                },
                "done": False,
                "prompt_eval_count": 99,
            }
        ),
        b"not json at all\n",
        ollama_line({"message": {"content": "!"}, "done": True, "prompt_eval_count": 4, "eval_count": 2}),
    ]
    assert collect(app_mod, monkeypatch, "ollama", lines) == [
        ev(type_="thinking"),
        ev(type_="tool_call", tool_event={"name": "echo", "status": "streaming", "args": {"text": "yo"}}),
        ev("Hi"),
        ev(type_="error"),
        ev("!", done=True, usage={"input_tokens": 4, "output_tokens": 2}),
    ]


@pytest.mark.parametrize("raw", [b"[1, 2]\n", b'"text"\n', b"42\n", b"null\n"])
def test_ollama_non_dict_line_is_error_then_recovers(app_mod, monkeypatch, raw):
    lines = [raw, ollama_line({"message": {"content": "ok"}, "done": True})]
    assert collect(app_mod, monkeypatch, "ollama", lines) == [
        ev(type_="error"),
        ev("ok", done=True),
    ]


def test_ollama_invalid_utf8_line_is_error_then_recovers(app_mod, monkeypatch):
    lines = [b'{"message": {"content": "\xff"}}\n', ollama_line({"message": {"content": "ok"}, "done": True})]
    assert collect(app_mod, monkeypatch, "ollama", lines) == [
        ev(type_="error"),
        ev("ok", done=True),
    ]


def test_ollama_usage_only_on_done_and_absent_counts(app_mod, monkeypatch):
    lines = [
        ollama_line({"message": {"content": "a"}, "done": False, "prompt_eval_count": 5, "eval_count": 5}),
        ollama_line({"message": {"content": ""}, "done": True}),
    ]
    assert collect(app_mod, monkeypatch, "ollama", lines) == [
        ev("a"),
        ev("", done=True),
    ]


@pytest.mark.parametrize(
    "call,expected",
    [
        (
            {"function": {"name": "echo", "arguments": '{"text": "hi"}'}},
            {"name": "echo", "status": "streaming", "args": {"text": "hi"}},
        ),
        ({"function": {"name": "echo", "arguments": "not json"}}, {"name": "echo", "status": "streaming", "args": {}}),
        ({"function": {}}, {"name": "", "status": "streaming", "args": {}}),
        ("not-a-dict", {"name": "", "status": "streaming", "args": {}}),
    ],
)
def test_ollama_tool_call_variants(app_mod, monkeypatch, call, expected):
    lines = [ollama_line({"message": {"content": "", "tool_calls": [call]}, "done": True})]
    assert collect(app_mod, monkeypatch, "ollama", lines) == [
        ev(type_="tool_call", tool_event=expected),
        ev("", done=True),
    ]


def test_ollama_empty_thinking_and_non_string_content(app_mod, monkeypatch):
    lines = [
        ollama_line({"message": {"thinking": "", "content": 42}, "done": False}),
        ollama_line({"done": True, "prompt_eval_count": 1, "eval_count": 1}),
    ]
    assert collect(app_mod, monkeypatch, "ollama", lines) == [
        ev(""),
        ev("", done=True, usage={"input_tokens": 1, "output_tokens": 1}),
    ]


def test_ollama_deadline_expiry_mid_stream_raises_after_prefix(app_mod, monkeypatch):
    def gen():
        yield ollama_line({"message": {"content": "first"}, "done": False})
        time.sleep(0.3)
        yield ollama_line({"message": {"content": "second"}, "done": True})

    configure(monkeypatch, "ollama")
    seen = []
    with patch.object(app_mod, "urlopen", lambda req, timeout=None: _Stream(gen())):
        with pytest.raises(app_mod.ProviderError, match="deadline"):
            for event in app_mod.stream_agent("q", "system", deadline=time.monotonic() + 0.1):
                seen.append(event)
    assert seen == [ev("first")]


def test_ollama_mid_stream_transport_error_propagates_raw(app_mod, monkeypatch):
    def gen():
        yield ollama_line({"message": {"content": "partial"}, "done": False})
        raise OSError("connection reset by peer")

    configure(monkeypatch, "ollama")
    seen = []
    with patch.object(app_mod, "urlopen", lambda req, timeout=None: _Stream(gen())):
        with pytest.raises(OSError, match="connection reset"):
            for event in app_mod.stream_agent("q", "system"):
                seen.append(event)
    assert seen == [ev("partial")]
