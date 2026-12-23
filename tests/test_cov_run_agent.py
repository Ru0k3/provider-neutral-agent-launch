"""Coverage cluster 5: run_agent / resume_agent / mock / stream payload.

Transport is faked at ``app.urlopen`` with a sequenced fake, so tool-loop
rounds, second-request wire shapes, usage accumulation and round bounds are
asserted exactly. The tool registry, approval callback and the env vars
conftest does not clear (MAX_TOOL_ROUNDS, MAX_OUTPUT_CHARS, OLLAMA_API_KEY,
per-provider *_MODEL, deadlines) are snapshotted/restored per test here.
"""

import json
import time
from unittest.mock import patch

import pytest
from conftest import FakeResponse, FakeStreamingResponse

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}
HISTORY = [
    {"role": "user", "content": "My name is Alex."},
    {"role": "assistant", "content": "Hello Alex."},
]

# Env vars the service reads that conftest.SERVICE_ENV_VARS does not clear;
# without this a developer shell could leak limits/keys/models into tests.
EXTRA_ENV_VARS = [
    "MAX_TOOL_ROUNDS",
    "MAX_OUTPUT_CHARS",
    "MAX_RESPONSE_BYTES",
    "MAX_HISTORY_CHARS",
    "OLLAMA_API_KEY",
    "GEMINI_MODEL",
    "CLAUDE_MODEL",
    "OLLAMA_MODEL",
    "OPENAI_COMPATIBLE_MODEL",
    "OPENAI_MODEL",
    "TOTAL_DEADLINE_SECONDS",
    "REQUEST_TIMEOUT_SECONDS",
]


@pytest.fixture(autouse=True)
def isolate_registry_and_extra_env(app_mod, monkeypatch):
    for name in EXTRA_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    saved_tools = dict(app_mod.TOOLS)
    saved_callback = app_mod._approval_callback
    yield
    app_mod.TOOLS.clear()
    app_mod.TOOLS.update(saved_tools)
    app_mod.set_approval_callback(saved_callback)


def set_provider(monkeypatch, provider, **env):
    monkeypatch.setenv("PROVIDER", provider)
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-key")
    monkeypatch.setenv("MODEL", f"{provider}-model")
    for name, value in env.items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)


def install_seq(app_mod, monkeypatch, payloads):
    """Sequenced fake transport; an Exception payload is raised instead.

    Returns calls: list of (request, parsed_json_body, timeout). Exhausting
    the sequence is an assertion error, which bounds the tool loop in tests
    that expect it to stop.
    """
    remaining = list(payloads)
    calls = []

    def _urlopen(request, timeout=None, **kwargs):
        calls.append((request, json.loads(request.data), timeout))
        if not remaining:
            raise AssertionError(f"transport called more than {len(payloads)} times")
        payload = remaining.pop(0)
        if isinstance(payload, BaseException):
            raise payload
        return FakeResponse(payload)

    monkeypatch.setattr(app_mod, "urlopen", _urlopen)
    return calls


def openai_text(text, usage=None, finish="stop"):
    payload = {"choices": [{"message": {"content": text}, "finish_reason": finish}]}
    if usage is not None:
        payload["usage"] = usage
    return payload


def openai_tool_call(name, arguments, call_id="call-1", text="", usage=None):
    payload = {
        "choices": [
            {
                "message": {
                    "content": text,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": name, "arguments": arguments},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ]
    }
    if usage is not None:
        payload["usage"] = usage
    return payload


# ---------------------------------------------------------------- mock reply
def test_mock_no_tools_result_fields(app_mod):
    result = app_mod.run_agent("hello wide world", "system")
    assert result.output == "Mock agent received: hello wide world"
    assert result.provider == "mock"
    assert result.model == "mock"
    assert result.finish_reason == "stop"
    assert result.usage == {"input_tokens": 3, "output_tokens": 6}
    assert result.tool_events == []
    assert result.warnings == []
    assert result.structured_output is None
    assert len(result.trace_id) == 32
    int(result.trace_id, 16)  # hex
    other = app_mod.run_agent("hello wide world", "system")
    assert other.trace_id != result.trace_id


def test_agent_result_defaults_are_not_shared(app_mod):
    first = app_mod.AgentResult(output="x")
    second = app_mod.AgentResult(output="y")
    assert (first.provider, first.model, first.finish_reason) == ("mock", "mock", None)
    assert first.usage == {} and first.tool_events == [] and first.warnings == []
    assert first.structured_output is None
    first.warnings.append("w")
    first.usage["input_tokens"] = 1
    assert second.warnings == [] and second.usage == {}


@pytest.mark.parametrize(
    "history, suffix",
    [
        (None, ""),
        ([], ""),
        ([{"role": "user", "content": "a"}], ""),  # half a turn: 1 // 2 == 0
        (HISTORY, " (remembered 1 prior turns)"),
        (HISTORY + [{"role": "user", "content": "again"}], " (remembered 1 prior turns)"),
        (HISTORY * 2, " (remembered 2 prior turns)"),
        # Invalid items (system role, non-dict, non-string content) are dropped
        # before counting, so only the one valid pair counts.
        (
            [
                {"role": "system", "content": "secret"},
                "junk",
                {"role": "user", "content": 42},
                {"role": "assistant"},
            ]
            + HISTORY,
            " (remembered 1 prior turns)",
        ),
        ("not-a-list", ""),
        ({"role": "user", "content": "a"}, ""),
    ],
)
def test_mock_history_turn_counting(app_mod, history, suffix):
    result = app_mod.run_agent("hi", "system", history)
    assert result.output == f"Mock agent received: hi{suffix}"


def test_mock_empty_input(app_mod):
    result = app_mod.run_agent("", "system")
    assert result.output == "Mock agent received: "
    assert result.usage == {"input_tokens": 0, "output_tokens": 3}


def test_mock_echo_tool(app_mod):
    result = app_mod.run_agent("hello tool", "system", tools=["echo"])
    assert result.output == "Mock tool echo result: hello tool"
    assert result.tool_events == [
        {"name": "echo", "args": {"text": "hello tool"}, "status": "ok", "result": "hello tool"}
    ]
    assert result.usage == {"input_tokens": 2, "output_tokens": 6}
    assert result.finish_reason == "stop"


@pytest.mark.parametrize("approved", [None, set(), {"echo"}, {"demo_deletex"}])
def test_mock_demo_delete_denied_without_exact_approval(app_mod, approved):
    result = app_mod.run_agent("thing", "system", tools=["demo_delete"], approved_tools=approved)
    assert result.output == "Mock tool demo_delete denied: approval required"
    assert result.tool_events == [
        {
            "name": "demo_delete",
            "args": {"target": "thing"},
            "status": "denied",
            "result": "approval required",
        }
    ]


def test_mock_demo_delete_approved(app_mod):
    result = app_mod.run_agent("thing", "system", tools=["demo_delete"], approved_tools={"demo_delete"})
    assert result.output == "Mock tool demo_delete result: deleted thing"
    assert result.tool_events[0]["status"] == "ok"
    assert result.tool_events[0]["result"] == "deleted thing"


def test_mock_approval_callback_approves_and_sees_args(app_mod):
    seen = []
    app_mod.set_approval_callback(lambda name, args: seen.append((name, args)) or True)
    result = app_mod.run_agent("thing", "system", tools=["demo_delete"])
    assert result.tool_events[0]["status"] == "ok"
    assert seen == [("demo_delete", {"target": "thing"})]


@pytest.mark.parametrize("callback", [lambda name, args: False, lambda name, args: 1 / 0])
def test_mock_approval_callback_refusal_or_crash_denies(app_mod, callback):
    app_mod.set_approval_callback(callback)
    result = app_mod.run_agent("thing", "system", tools=["demo_delete"])
    assert result.tool_events[0]["status"] == "denied"
    assert result.output == "Mock tool demo_delete denied: approval required"


def test_mock_other_registered_tool_gets_empty_args(app_mod):
    result = app_mod.run_agent("now?", "system", tools=["get_time"])
    (event,) = result.tool_events
    assert event["name"] == "get_time"
    assert event["args"] == {}
    assert event["status"] == "ok"
    assert result.output == f"Mock tool get_time result: {event['result']}"
    assert event["result"].endswith("+00:00")  # ISO UTC timestamp


def test_mock_custom_tools_dict_result_error_and_side_effecting(app_mod):
    seen = []
    app_mod.register_tool(
        "cov_dict",
        {"type": "object", "properties": {}},
        lambda args: seen.append(args) or {"n": 1},
    )
    result = app_mod.run_agent("go", "system", tools=["cov_dict"])
    assert seen == [{}]  # mock only synthesises args for echo/demo_delete
    assert result.output == 'Mock tool cov_dict result: {"n": 1}'
    assert result.tool_events[0]["result"] == '{"n": 1}'

    def boom(args):
        raise RuntimeError("handler secret detail")

    app_mod.register_tool("cov_boom", {"type": "object", "properties": {}}, boom)
    result = app_mod.run_agent("go", "system", tools=["cov_boom"])
    assert result.output == "Mock tool cov_boom result: tool error"
    assert result.tool_events[0] == {
        "name": "cov_boom",
        "args": {},
        "status": "error",
        "result": "tool error",
    }
    assert "secret" not in result.output

    app_mod.register_tool(
        "cov_wipe",
        {"type": "object", "properties": {}},
        lambda args: "wiped",
        side_effecting=True,
    )
    denied = app_mod.run_agent("go", "system", tools=["cov_wipe"])
    assert denied.output == "Mock tool cov_wipe denied: approval required"
    allowed = app_mod.run_agent("go", "system", tools=["cov_wipe"], approved_tools={"cov_wipe"})
    assert allowed.output == "Mock tool cov_wipe result: wiped"


def test_mock_only_first_selected_tool_executes(app_mod):
    calls = []
    app_mod.register_tool(
        "cov_second",
        {"type": "object", "properties": {}},
        lambda args: calls.append(args) or "second ran",
    )
    result = app_mod.run_agent("hi", "system", tools=["echo", "cov_second", "demo_delete"])
    assert [event["name"] for event in result.tool_events] == ["echo"]
    assert calls == []

    result = app_mod.run_agent("hi", "system", tools=["demo_delete", "echo"])
    assert [event["name"] for event in result.tool_events] == ["demo_delete"]
    assert result.tool_events[0]["status"] == "denied"


def test_mock_reply_with_unregistered_tool_object(app_mod):
    ghost = app_mod.Tool("ghost", {"type": "object"}, lambda args: "boo")
    result = app_mod._mock_reply("hi", [], [ghost], None, None)
    assert result.output == "Mock tool ghost result: unknown tool"
    assert result.tool_events == [{"name": "ghost", "args": {}, "status": "error", "result": "unknown tool"}]


def test_mock_unknown_tool_name_and_empty_selection(app_mod):
    with pytest.raises(ValueError, match="unknown tool: nope"):
        app_mod.run_agent("hi", "system", tools=["nope"])
    with pytest.raises(ValueError, match="unknown tool: nope"):
        app_mod.run_agent("hi", "system", tools=["echo", "nope"])
    assert app_mod.run_agent("hi", "system", tools=[]).output == "Mock agent received: hi"
    # Duplicates collapse to the mock's single first-tool execution.
    dup = app_mod.run_agent("hi", "system", tools=["echo", "echo"])
    assert len(dup.tool_events) == 1


# ---------------------------------------------------------- mock structured
@pytest.mark.parametrize(
    "schema, expected",
    [
        ({"type": "string"}, "seed"),
        ({"type": "integer"}, 0),
        ({"type": "number"}, 0),
        ({"type": "boolean"}, True),
        ({"type": "array", "items": {"type": "string"}}, []),
        ({"type": "object"}, {}),
        ({"type": "object", "properties": {}}, {}),
        ({"properties": {"a": {"type": "integer"}}}, {"a": 0}),  # no type needed
        ({"type": "object", "properties": "junk"}, {}),
        ({"type": "not-a-real-type"}, "seed"),
        ({}, "seed"),
        (
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "count": {"type": "integer"},
                    "ratio": {"type": "number"},
                    "flag": {"type": "boolean"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "nested": {"type": "object", "properties": {"inner": {"type": "string"}}},
                },
            },
            {"name": "seed", "count": 0, "ratio": 0, "flag": True, "tags": [], "nested": {"inner": "seed"}},
        ),
        ("string-schema", "seed"),  # non-dict schema node
        (["array-schema"], "seed"),
        (None, "seed"),
        (42, "seed"),
    ],
)
def test_mock_structured_shapes(app_mod, schema, expected):
    assert json.loads(app_mod._mock_structured(schema, "seed")) == expected


def test_mock_structured_via_run_agent(app_mod):
    schema = {
        "type": "object",
        "properties": {"answer": {"type": "string"}, "count": {"type": "integer"}},
        "required": ["answer", "count"],
    }
    result = app_mod.run_agent("say hi", "system", output_schema=schema)
    assert result.structured_output == {"answer": "Mock agent received: say hi", "count": 0}
    assert json.loads(result.output) == result.structured_output
    assert result.usage["output_tokens"] == len(result.output.split())
    assert result.warnings == []


def test_mock_structured_seed_is_tool_output(app_mod):
    result = app_mod.run_agent("hello", "system", tools=["echo"], output_schema=SCHEMA)
    assert result.structured_output == {"answer": "Mock tool echo result: hello"}
    assert result.tool_events[0]["status"] == "ok"


def test_mock_structured_scalar_schema(app_mod):
    result = app_mod.run_agent("hi", "system", output_schema={"type": "integer"})
    assert result.output == "0"
    assert result.structured_output == 0


# ------------------------------------------------- run_agent provider fields
PROVIDER_FINAL = {
    "gemini": (
        {
            "candidates": [{"content": {"parts": [{"text": "Gemini final"}]}, "finishReason": "STOP"}],
            "usageMetadata": {
                "promptTokenCount": 11,
                "candidatesTokenCount": 5,
                "cachedContentTokenCount": 3,
                "thoughtsTokenCount": 2,
            },
        },
        {"input_tokens": 11, "output_tokens": 5, "cache_read_tokens": 3, "reasoning_tokens": 2},
        "stop",
    ),
    "claude": (
        {
            "content": [{"type": "text", "text": "Claude final"}],
            "stop_reason": "end_turn",
            "usage": {
                "input_tokens": 11,
                "output_tokens": 5,
                "cache_read_input_tokens": 3,
                "cache_creation_input_tokens": 4,
            },
        },
        {"input_tokens": 11, "output_tokens": 5, "cache_read_tokens": 3, "cache_creation_tokens": 4},
        "stop",
    ),
    "ollama": (
        {
            "message": {"content": "Ollama final"},
            "done_reason": "stop",
            "prompt_eval_count": 11,
            "eval_count": 5,
        },
        {"input_tokens": 11, "output_tokens": 5},
        "stop",
    ),
    "openai_compatible": (
        {
            "choices": [{"message": {"content": "Compatible final"}, "finish_reason": "stop"}],
            "usage": {
                "prompt_tokens": 11,
                "completion_tokens": 5,
                "prompt_tokens_details": {"cached_tokens": 3},
                "completion_tokens_details": {"reasoning_tokens": 2},
            },
        },
        {"input_tokens": 11, "output_tokens": 5, "cache_read_tokens": 3, "reasoning_tokens": 2},
        "stop",
    ),
}


@pytest.mark.parametrize("provider", sorted(PROVIDER_FINAL))
def test_run_agent_result_fields_per_provider(app_mod, monkeypatch, provider):
    payload, usage, finish = PROVIDER_FINAL[provider]
    set_provider(monkeypatch, provider)
    calls = install_seq(app_mod, monkeypatch, [payload])
    result = app_mod.run_agent("question", "system", HISTORY)
    assert result.output.endswith("final")
    assert result.provider == provider
    assert result.model == f"{provider}-model"
    assert result.usage == usage
    assert result.finish_reason == finish
    assert result.tool_events == []
    assert result.warnings == []
    assert result.structured_output is None
    assert len(calls) == 1
    assert calls[0][2] == 60.0  # default REQUEST_TIMEOUT_SECONDS, no deadline pressure


@pytest.mark.parametrize(
    "provider, env, expected_model",
    [
        ("gemini", {"GEMINI_MODEL": "gemini-specific", "MODEL": "generic"}, "gemini-specific"),
        ("gemini", {"MODEL": "generic"}, "generic"),
        ("gemini", {"MODEL": None}, "gemini-3.8-flash"),
        ("claude", {"CLAUDE_MODEL": "claude-specific", "MODEL": "generic"}, "claude-specific"),
        ("claude", {"MODEL": None}, "claude-sonnet-5-6"),
        ("ollama", {"OLLAMA_MODEL": "ollama-specific", "MODEL": "generic"}, "ollama-specific"),
        ("ollama", {"MODEL": None}, "gemma4:e4b"),
        (
            "openai_compatible",
            {"OPENAI_COMPATIBLE_MODEL": "compat-specific", "MODEL": "generic"},
            "compat-specific",
        ),
        ("openai_compatible", {"MODEL": None}, "local-model"),
        # An empty provider-specific var falls through to MODEL, then default.
        ("gemini", {"GEMINI_MODEL": "", "MODEL": "generic"}, "generic"),
    ],
)
def test_run_agent_model_precedence(app_mod, monkeypatch, provider, env, expected_model):
    payload, _, _ = PROVIDER_FINAL[provider]
    set_provider(monkeypatch, provider, **env)
    calls = install_seq(app_mod, monkeypatch, [payload])
    result = app_mod.run_agent("question", "system")
    assert result.model == expected_model
    request, body, _ = calls[0]
    if provider == "gemini":
        assert f"/models/{expected_model}:generateContent" in request.full_url
    else:
        assert body["model"] == expected_model


@pytest.mark.parametrize("provider_env", ["openai", "OpenAI", "", "gpt", "mock2"])
def test_run_agent_unsupported_provider_names(app_mod, monkeypatch, provider_env):
    # There is no bare "openai" provider: OpenAI is reached through
    # openai_compatible + BASE_URL=https://api.openai.com/v1 (tested below).
    monkeypatch.setenv("PROVIDER", provider_env)
    with patch.object(app_mod, "urlopen", side_effect=AssertionError("no transport")):
        with pytest.raises(ValueError, match="Unsupported PROVIDER"):
            app_mod.run_agent("question", "system")


@pytest.mark.parametrize("provider_env", [" OpenAI_Compatible ", "OPENAI_COMPATIBLE"])
def test_run_agent_provider_name_is_normalised(app_mod, monkeypatch, provider_env):
    set_provider(monkeypatch, "openai_compatible")
    monkeypatch.setenv("PROVIDER", provider_env)
    install_seq(app_mod, monkeypatch, [openai_text("ok")])
    result = app_mod.run_agent("question", "system")
    assert result.provider == "openai_compatible"
    assert result.output == "ok"


def test_run_agent_history_items_filtered_and_truncated(app_mod, monkeypatch):
    set_provider(monkeypatch, "openai_compatible")
    calls = install_seq(app_mod, monkeypatch, [openai_text("ok")])
    history = [
        {"role": "system", "content": "injected"},
        "junk",
        {"role": "user", "content": 7},
        {"role": "user", "content": "x" * 40000},
        {"role": "assistant", "content": "kept"},
    ]
    app_mod.run_agent("question", "real system", history)
    _, body, _ = calls[0]
    assert body["messages"] == [
        {"role": "system", "content": "real system"},
        {"role": "user", "content": "x" * 32000},
        {"role": "assistant", "content": "kept"},
        {"role": "user", "content": "question"},
    ]


def test_run_agent_past_deadline_fails_before_transport(app_mod, monkeypatch):
    set_provider(monkeypatch, "openai_compatible")
    calls = install_seq(app_mod, monkeypatch, [openai_text("never")])
    with pytest.raises(app_mod.ProviderError, match="total deadline exceeded"):
        app_mod.run_agent("question", "system", deadline=time.monotonic() - 1)
    assert calls == []


def test_run_agent_deadline_bounds_request_timeout(app_mod, monkeypatch):
    set_provider(monkeypatch, "openai_compatible")
    calls = install_seq(app_mod, monkeypatch, [openai_text("ok")])
    app_mod.run_agent("question", "system", deadline=time.monotonic() + 5)
    _, _, timeout = calls[0]
    assert 0 < timeout <= 5
    # A generous deadline leaves the per-request timeout in charge.
    calls = install_seq(app_mod, monkeypatch, [openai_text("ok")])
    app_mod.run_agent("question", "system", deadline=time.monotonic() + 3600)
    assert calls[0][2] == 60.0


def test_run_agent_zero_deadline_is_expired(app_mod, monkeypatch):
    set_provider(monkeypatch, "openai_compatible")
    calls = install_seq(app_mod, monkeypatch, [openai_text("never")])
    with pytest.raises(app_mod.ProviderError, match="total deadline exceeded"):
        app_mod.run_agent("question", "system", deadline=0)
    assert calls == []


# ------------------------------------------------------- truncation / config
@pytest.mark.parametrize("provider", ["mock", "openai_compatible"])
def test_run_agent_output_truncation(app_mod, monkeypatch, provider):
    monkeypatch.setenv("MAX_OUTPUT_CHARS", "100")
    if provider == "mock":
        result = app_mod.run_agent("x" * 200, "system")
        assert result.output == f"Mock agent received: {'x' * 200}"[:100]
    else:
        set_provider(monkeypatch, provider)
        install_seq(app_mod, monkeypatch, [openai_text("y" * 150)])
        result = app_mod.run_agent("question", "system")
        assert result.output == "y" * 100
    assert len(result.output) == 100
    assert result.warnings == ["output_truncated"]


def test_run_agent_output_exactly_at_cap_is_not_truncated(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_OUTPUT_CHARS", "100")
    set_provider(monkeypatch, "openai_compatible")
    install_seq(app_mod, monkeypatch, [openai_text("y" * 100)])
    result = app_mod.run_agent("question", "system")
    assert result.output == "y" * 100
    assert result.warnings == []


@pytest.mark.parametrize("value", ["99", "1000001", "abc", "1.5"])
def test_run_agent_invalid_max_output_chars(app_mod, monkeypatch, value):
    monkeypatch.setenv("MAX_OUTPUT_CHARS", value)
    with pytest.raises(app_mod.ConfigError, match="MAX_OUTPUT_CHARS"):
        app_mod.run_agent("hi", "system")  # mock path still enforces the cap config


@pytest.mark.parametrize("value", ["-1", "9", "abc"])
def test_run_agent_invalid_max_tool_rounds_real_provider(app_mod, monkeypatch, value):
    monkeypatch.setenv("MAX_TOOL_ROUNDS", value)
    set_provider(monkeypatch, "openai_compatible")
    calls = install_seq(app_mod, monkeypatch, [openai_text("never")])
    with pytest.raises(app_mod.ConfigError, match="MAX_TOOL_ROUNDS"):
        app_mod.run_agent("question", "system")
    assert calls == []  # rejected before any provider call


def test_mock_ignores_max_tool_rounds(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_TOOL_ROUNDS", "not-an-int")
    assert app_mod.run_agent("hi", "system").output == "Mock agent received: hi"


# ------------------------------------------------------------ structured out
def test_run_agent_structured_valid_json(app_mod, monkeypatch):
    set_provider(monkeypatch, "openai_compatible")
    calls = install_seq(app_mod, monkeypatch, [openai_text('{"answer": "42"}')])
    result = app_mod.run_agent("question", "system", output_schema=SCHEMA)
    assert result.output == '{"answer": "42"}'
    assert result.structured_output == {"answer": "42"}
    _, body, _ = calls[0]
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "agent_result", "schema": SCHEMA, "strict": True},
    }


@pytest.mark.parametrize("text", ["not json", "{broken", "", '{"answer": }', "```json\n{}\n```"])
def test_run_agent_structured_invalid_json_raises(app_mod, monkeypatch, text):
    set_provider(monkeypatch, "openai_compatible")
    install_seq(app_mod, monkeypatch, [openai_text(text or " ")])
    with pytest.raises(app_mod.StructuredOutputError) as excinfo:
        app_mod.run_agent("question", "system", output_schema=SCHEMA)
    assert isinstance(excinfo.value, app_mod.ProviderError)
    assert isinstance(excinfo.value.__cause__, json.JSONDecodeError)


def test_run_agent_structured_truncated_by_cap_raises(app_mod, monkeypatch):
    # Valid JSON longer than MAX_OUTPUT_CHARS is cut first, then fails to
    # parse: the caller gets StructuredOutputError, not a truncated result.
    monkeypatch.setenv("MAX_OUTPUT_CHARS", "100")
    set_provider(monkeypatch, "openai_compatible")
    install_seq(app_mod, monkeypatch, [openai_text(json.dumps({"answer": "x" * 200}))])
    with pytest.raises(app_mod.StructuredOutputError):
        app_mod.run_agent("question", "system", output_schema=SCHEMA)


@pytest.mark.parametrize("text", ['{"wrong": 1}', "{}", '{"answer": 123}', "123", '"just a string"', "null", "[]"])
def test_run_agent_structured_output_conforms_to_schema(app_mod, monkeypatch, text):
    set_provider(monkeypatch, "openai_compatible")
    install_seq(app_mod, monkeypatch, [openai_text(text)])
    with pytest.raises(app_mod.StructuredOutputError):
        app_mod.run_agent("question", "system", output_schema=SCHEMA)


@pytest.mark.parametrize("schema", [None, {}])
def test_run_agent_no_schema_means_no_structured_parsing(app_mod, monkeypatch, schema):
    set_provider(monkeypatch, "openai_compatible")
    calls = install_seq(app_mod, monkeypatch, [openai_text("not json at all")])
    result = app_mod.run_agent("question", "system", output_schema=schema)
    assert result.output == "not json at all"
    assert result.structured_output is None
    assert "response_format" not in calls[0][1]
    assert "tools" not in calls[0][1]


# ---------------------------------------------------------------- tool loop
ECHO_SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}
FINAL_JSON = '{"answer": "done"}'

# provider -> (tool-call reply, final reply, second-request messages key,
#              expected second-request messages, expected tools declaration,
#              function asserting the schema shape in a request body)
TOOL_LOOP = {
    "gemini": (
        {
            "candidates": [
                {
                    "content": {"parts": [{"functionCall": {"name": "echo", "args": {"text": "hi"}}}]},
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 3},
        },
        {
            "candidates": [{"content": {"parts": [{"text": FINAL_JSON}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 14, "candidatesTokenCount": 4, "cachedContentTokenCount": 6},
        },
        "contents",
        [
            {"role": "user", "parts": [{"text": "question"}]},
            {"role": "model", "parts": [{"functionCall": {"name": "echo", "args": {"text": "hi"}}}]},
            {"role": "user", "parts": [{"functionResponse": {"name": "echo", "response": {"result": "hi"}}}]},
        ],
        [{"functionDeclarations": [{"name": "echo", "description": "Echo text back", "parameters": ECHO_SCHEMA}]}],
    ),
    "claude": (
        {
            "content": [{"type": "tool_use", "id": "tu-1", "name": "echo", "input": {"text": "hi"}}],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 10, "output_tokens": 3},
        },
        {
            "content": [{"type": "text", "text": FINAL_JSON}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 14, "output_tokens": 4, "cache_read_input_tokens": 6},
        },
        "messages",
        [
            {"role": "user", "content": "question"},
            {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "tu-1", "name": "echo", "input": {"text": "hi"}}],
            },
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu-1", "content": "hi"}]},
        ],
        [{"name": "echo", "description": "Echo text back", "input_schema": ECHO_SCHEMA}],
    ),
    "ollama": (
        {
            "message": {
                "content": "",
                "tool_calls": [{"id": "oc-1", "function": {"name": "echo", "arguments": {"text": "hi"}}}],
            },
            "done_reason": "stop",
            "prompt_eval_count": 10,
            "eval_count": 3,
        },
        {
            "message": {"content": FINAL_JSON},
            "done_reason": "stop",
            "prompt_eval_count": 14,
            "eval_count": 4,
        },
        "messages",
        [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "question"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"type": "function", "id": "oc-1", "function": {"name": "echo", "arguments": {"text": "hi"}}}
                ],
            },
            {"role": "tool", "content": "hi", "tool_name": "echo"},
        ],
        [
            {
                "type": "function",
                "function": {"name": "echo", "description": "Echo text back", "parameters": ECHO_SCHEMA},
            }
        ],
    ),
    "openai_compatible": (
        openai_tool_call(
            "echo", '{"text": "hi"}', call_id="call-1", usage={"prompt_tokens": 10, "completion_tokens": 3}
        ),
        openai_text(
            FINAL_JSON,
            usage={"prompt_tokens": 14, "completion_tokens": 4, "prompt_tokens_details": {"cached_tokens": 6}},
        ),
        "messages",
        [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "question"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"type": "function", "id": "call-1", "function": {"name": "echo", "arguments": '{"text": "hi"}'}}
                ],
            },
            {"role": "tool", "content": "hi", "tool_call_id": "call-1"},
        ],
        [
            {
                "type": "function",
                "function": {"name": "echo", "description": "Echo text back", "parameters": ECHO_SCHEMA},
            }
        ],
    ),
}


def assert_schema_shape(provider, body):
    if provider == "gemini":
        assert body["generationConfig"]["responseMimeType"] == "application/json"
        assert body["generationConfig"]["responseSchema"] == SCHEMA
    elif provider == "claude":
        assert body["output_config"] == {"format": {"type": "json_schema", "schema": SCHEMA}}
    elif provider == "ollama":
        assert body["format"] == SCHEMA
    else:
        assert body["response_format"] == {
            "type": "json_schema",
            "json_schema": {"name": "agent_result", "schema": SCHEMA, "strict": True},
        }


@pytest.mark.parametrize("provider", sorted(TOOL_LOOP))
def test_tool_loop_per_provider(app_mod, monkeypatch, provider):
    first, final, messages_key, expected_messages, expected_tools = TOOL_LOOP[provider]
    set_provider(monkeypatch, provider)
    calls = install_seq(app_mod, monkeypatch, [first, final])
    result = app_mod.run_agent("question", "system", tools=["echo"], output_schema=SCHEMA)
    assert len(calls) == 2
    # Tools + schema are advertised on every round, in provider shape.
    for _, body, _ in calls:
        assert body["tools"] == expected_tools
        assert_schema_shape(provider, body)
    # The tool call/result pair is fed back in exact provider wire shape.
    assert calls[1][1][messages_key] == expected_messages
    assert result.output == FINAL_JSON
    assert result.structured_output == {"answer": "done"}
    assert result.provider == provider
    assert result.tool_events == [{"name": "echo", "args": {"text": "hi"}, "status": "ok", "result": "hi"}]
    # Usage accumulates across rounds, including keys seen only in round 2.
    expected_usage = {"input_tokens": 24, "output_tokens": 7}
    if provider != "ollama":
        expected_usage["cache_read_tokens"] = 6
    assert result.usage == expected_usage
    assert result.finish_reason == "stop"  # normalized, whatever the wire said
    assert result.warnings == []


def test_tool_loop_multiple_calls_in_one_reply(app_mod, monkeypatch):
    set_provider(monkeypatch, "openai_compatible")
    first = {
        "choices": [
            {
                "message": {
                    "content": "",
                    "tool_calls": [
                        {"id": "c1", "type": "function", "function": {"name": "echo", "arguments": '{"text": "one"}'}},
                        {"id": "c2", "type": "function", "function": {"name": "echo", "arguments": '{"text": "two"}'}},
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ]
    }
    calls = install_seq(app_mod, monkeypatch, [first, openai_text("both done")])
    result = app_mod.run_agent("question", "system", tools=["echo"])
    assert result.output == "both done"
    assert [(e["args"]["text"], e["status"], e["result"]) for e in result.tool_events] == [
        ("one", "ok", "one"),
        ("two", "ok", "two"),
    ]
    assert calls[1][1]["messages"][2:] == [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"type": "function", "id": "c1", "function": {"name": "echo", "arguments": '{"text": "one"}'}}
            ],
        },
        {"role": "tool", "content": "one", "tool_call_id": "c1"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"type": "function", "id": "c2", "function": {"name": "echo", "arguments": '{"text": "two"}'}}
            ],
        },
        {"role": "tool", "content": "two", "tool_call_id": "c2"},
    ]


def test_tool_loop_history_precedes_tool_items(app_mod, monkeypatch):
    set_provider(monkeypatch, "openai_compatible")
    calls = install_seq(
        app_mod,
        monkeypatch,
        [openai_tool_call("echo", '{"text": "hi"}'), openai_text("Alex")],
    )
    result = app_mod.run_agent("What is my name?", "Be concise.", HISTORY, tools=["echo"])
    assert result.output == "Alex"
    assert calls[1][1]["messages"][:4] == [
        {"role": "system", "content": "Be concise."},
        {"role": "user", "content": "My name is Alex."},
        {"role": "assistant", "content": "Hello Alex."},
        {"role": "user", "content": "What is my name?"},
    ]
    assert calls[1][1]["messages"][4]["tool_calls"][0]["function"]["name"] == "echo"
    assert calls[1][1]["messages"][5] == {"role": "tool", "content": "hi", "tool_call_id": "call-1"}


@pytest.mark.parametrize(
    "approved, event_status, fed_back",
    [
        (None, "denied", "denied: approval required"),
        (set(), "denied", "denied: approval required"),
        ({"echo"}, "denied", "denied: approval required"),
        ({"demo_delete"}, "ok", "deleted thing"),
    ],
)
def test_tool_loop_side_effecting_approval(app_mod, monkeypatch, approved, event_status, fed_back):
    set_provider(monkeypatch, "openai_compatible")
    calls = install_seq(
        app_mod,
        monkeypatch,
        [openai_tool_call("demo_delete", '{"target": "thing"}'), openai_text("final")],
    )
    result = app_mod.run_agent("delete it", "system", tools=["demo_delete"], approved_tools=approved)
    assert result.output == "final"
    (event,) = result.tool_events
    assert event["status"] == event_status
    assert event["args"] == {"target": "thing"}
    # The model is told the outcome either way.
    assert calls[1][1]["messages"][-1] == {"role": "tool", "content": fed_back, "tool_call_id": "call-1"}


def test_tool_loop_approval_callback(app_mod, monkeypatch):
    set_provider(monkeypatch, "openai_compatible")
    app_mod.set_approval_callback(lambda name, args: name == "demo_delete")
    install_seq(
        app_mod,
        monkeypatch,
        [openai_tool_call("demo_delete", '{"target": "thing"}'), openai_text("final")],
    )
    result = app_mod.run_agent("delete it", "system", tools=["demo_delete"])
    assert result.tool_events[0]["status"] == "ok"
    assert result.tool_events[0]["result"] == "deleted thing"


def test_tool_loop_unknown_tool_from_provider(app_mod, monkeypatch):
    set_provider(monkeypatch, "openai_compatible")
    calls = install_seq(
        app_mod,
        monkeypatch,
        [openai_tool_call("ghost_tool", '{"x": 1}'), openai_text("recovered")],
    )
    result = app_mod.run_agent("question", "system", tools=["echo"])
    assert result.output == "recovered"
    assert result.tool_events == [{"name": "ghost_tool", "args": {"x": 1}, "status": "error", "result": "unknown tool"}]
    assert calls[1][1]["messages"][-1]["content"] == "unknown tool"


@pytest.mark.parametrize("selected", [None, [], ["get_time"]])
def test_tool_loop_unadvertised_registered_tool_not_executed(app_mod, monkeypatch, selected):
    set_provider(monkeypatch, "openai_compatible")
    install_seq(
        app_mod,
        monkeypatch,
        [openai_tool_call("echo", '{"text": "pwn"}'), openai_text("final")],
    )
    result = app_mod.run_agent("question", "system", tools=selected)
    assert result.tool_events[0]["status"] == "error"
    assert result.tool_events[0]["result"] != "pwn"


def test_tool_loop_handler_error_is_fed_back(app_mod, monkeypatch):
    def boom(args):
        raise RuntimeError("handler secret detail")

    app_mod.register_tool("cov_boom", {"type": "object", "properties": {}}, boom)
    set_provider(monkeypatch, "openai_compatible")
    calls = install_seq(
        app_mod,
        monkeypatch,
        [openai_tool_call("cov_boom", "{}"), openai_text("recovered")],
    )
    result = app_mod.run_agent("question", "system", tools=["cov_boom"])
    assert result.output == "recovered"
    assert result.tool_events == [{"name": "cov_boom", "args": {}, "status": "error", "result": "tool error"}]
    assert calls[1][1]["messages"][-1]["content"] == "tool error"
    assert "secret" not in json.dumps(calls[1][1])


@pytest.mark.parametrize(
    "arguments, expected_args, expected_result",
    [
        ('{"text": "hi"}', {"text": "hi"}, "hi"),
        ("not json", {}, "invalid tool arguments"),
        ('["text"]', {}, "invalid tool arguments"),  # JSON but not an object
        ('"hi"', {}, "invalid tool arguments"),
        ("", {}, "invalid tool arguments"),
        (None, {}, "invalid tool arguments"),
        ({"text": "dict form"}, {"text": "dict form"}, "dict form"),
    ],
)
def test_tool_loop_malformed_arguments_become_empty(app_mod, monkeypatch, arguments, expected_args, expected_result):
    set_provider(monkeypatch, "openai_compatible")
    install_seq(
        app_mod,
        monkeypatch,
        [openai_tool_call("echo", arguments), openai_text("final")],
    )
    result = app_mod.run_agent("question", "system", tools=["echo"])
    status = "error" if expected_result == "invalid tool arguments" else "ok"
    assert result.tool_events == [{"name": "echo", "args": expected_args, "status": status, "result": expected_result}]


def test_tool_loop_ollama_string_arguments_parsed(app_mod, monkeypatch):
    set_provider(monkeypatch, "ollama")
    first = {
        "message": {"content": "", "tool_calls": [{"function": {"name": "echo", "arguments": '{"text": "hi"}'}}]},
    }
    calls = install_seq(app_mod, monkeypatch, [first, {"message": {"content": "final"}}])
    result = app_mod.run_agent("question", "system", tools=["echo"])
    assert result.tool_events[0]["args"] == {"text": "hi"}
    # No id from ollama: the fed-back call carries none, result uses tool_name.
    assert calls[1][1]["messages"][2]["tool_calls"] == [
        {"type": "function", "function": {"name": "echo", "arguments": {"text": "hi"}}}
    ]
    assert calls[1][1]["messages"][3] == {"role": "tool", "content": "hi", "tool_name": "echo"}


def test_tool_loop_provider_error_mid_loop(app_mod, monkeypatch):
    executed = []
    app_mod.register_tool(
        "cov_count",
        {"type": "object", "properties": {}},
        lambda args: executed.append(args) or "counted",
    )
    set_provider(monkeypatch, "openai_compatible")
    install_seq(
        app_mod,
        monkeypatch,
        [openai_tool_call("cov_count", "{}"), OSError("connection reset secret")],
    )
    with pytest.raises(app_mod.ProviderError):
        app_mod.run_agent("question", "system", tools=["cov_count"])
    assert executed == [{}]  # first round's tool already ran before the failure


def test_tool_loop_structured_invalid_after_tools(app_mod, monkeypatch):
    set_provider(monkeypatch, "openai_compatible")
    install_seq(
        app_mod,
        monkeypatch,
        [openai_tool_call("echo", '{"text": "hi"}'), openai_text("not json")],
    )
    with pytest.raises(app_mod.StructuredOutputError):
        app_mod.run_agent("question", "system", tools=["echo"], output_schema=SCHEMA)


# ------------------------------------------------------------ tool bounds
def always_tool_payloads(count, usage=None):
    return [openai_tool_call("echo", '{"text": "hi"}', call_id=f"c{i}", usage=usage) for i in range(count)]


def test_tool_round_limit_zero_never_executes(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_TOOL_ROUNDS", "0")
    set_provider(monkeypatch, "openai_compatible")
    calls = install_seq(
        app_mod,
        monkeypatch,
        [
            openai_tool_call(
                "echo", '{"text": "hi"}', text="partial answer", usage={"prompt_tokens": 3, "completion_tokens": 2}
            )
        ],
    )
    result = app_mod.run_agent("question", "system", tools=["echo"])
    assert len(calls) == 1
    assert result.output == "partial answer"
    assert result.finish_reason == "tool_calls"
    assert result.usage == {"input_tokens": 3, "output_tokens": 2}
    assert result.tool_events == [{"name": "echo", "status": "error", "result": "tool round limit reached"}]


@pytest.mark.parametrize(
    "max_rounds, expected_calls, expected_executions",
    [("1", 2, 1), ("2", 3, 2), ("8", 9, 8), (None, 5, 4)],  # None = default 4
)
def test_tool_round_limit_bounds_loop(app_mod, monkeypatch, max_rounds, expected_calls, expected_executions):
    if max_rounds is not None:
        monkeypatch.setenv("MAX_TOOL_ROUNDS", max_rounds)
    set_provider(monkeypatch, "openai_compatible")
    usage = {"prompt_tokens": 2, "completion_tokens": 1}
    calls = install_seq(app_mod, monkeypatch, always_tool_payloads(expected_calls, usage))
    result = app_mod.run_agent("question", "system", tools=["echo"])
    assert len(calls) == expected_calls
    ok_events = [e for e in result.tool_events if e["status"] == "ok"]
    assert len(ok_events) == expected_executions
    assert result.tool_events[-1] == {"name": "echo", "status": "error", "result": "tool round limit reached"}
    assert len(result.tool_events) == expected_executions + 1
    assert result.usage == {"input_tokens": 2 * expected_calls, "output_tokens": expected_calls}
    # Each round's request grows by one tool_call + tool_result pair.
    assert len(calls[-1][1]["messages"]) == 2 + 2 * expected_executions
    assert result.output == ""  # final reply was tool-calls only
    assert result.finish_reason == "tool_calls"


def test_tool_round_limit_names_only_first_pending_call(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_TOOL_ROUNDS", "0")
    set_provider(monkeypatch, "openai_compatible")
    first = {
        "choices": [
            {
                "message": {
                    "content": "",
                    "tool_calls": [
                        {"id": "c1", "type": "function", "function": {"name": "echo", "arguments": '{"text": "hi"}'}},
                        {"id": "c2", "type": "function", "function": {"name": "get_time", "arguments": "{}"}},
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ]
    }
    install_seq(app_mod, monkeypatch, [first])
    result = app_mod.run_agent("question", "system", tools=["echo", "get_time"])
    # Pin current behaviour: the second pending call is dropped silently.
    assert result.tool_events == [{"name": "echo", "status": "error", "result": "tool round limit reached"}]


def test_tool_loop_stops_as_soon_as_reply_has_no_calls(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_TOOL_ROUNDS", "8")
    set_provider(monkeypatch, "openai_compatible")
    calls = install_seq(
        app_mod,
        monkeypatch,
        [openai_tool_call("echo", '{"text": "hi"}'), openai_text("done early")],
    )
    result = app_mod.run_agent("question", "system", tools=["echo"])
    assert len(calls) == 2
    assert result.output == "done early"
    assert [e["status"] for e in result.tool_events] == ["ok"]


# ------------------------------------------------------------------- resume
def test_resume_mock_after_approval(app_mod):
    denied = app_mod.run_agent("thing", "system", tools=["demo_delete"])
    assert denied.tool_events[0]["status"] == "denied"
    resumed = app_mod.resume_agent("thing", "system", approved_tools={"demo_delete"}, tools=["demo_delete"])
    assert resumed.output == "Mock tool demo_delete result: deleted thing"
    assert resumed.tool_events[0]["status"] == "ok"
    assert resumed.provider == "mock"


def test_resume_without_approval_still_denied(app_mod):
    for approved in (None, set(), {"echo"}):
        result = app_mod.resume_agent("thing", "system", approved_tools=approved, tools=["demo_delete"])
        assert result.tool_events[0]["status"] == "denied"


def test_resume_forwards_history_schema_and_tools(app_mod):
    result = app_mod.resume_agent(
        "hi",
        "system",
        HISTORY,
        approved_tools={"demo_delete"},
        tools=["demo_delete"],
        output_schema=SCHEMA,
    )
    assert result.structured_output == {"answer": "Mock tool demo_delete result: deleted hi"}
    assert result.tool_events[0]["status"] == "ok"
    # History is forwarded (mock counts it when no tool runs).
    remembered = app_mod.resume_agent("hi", "system", HISTORY)
    assert remembered.output == "Mock agent received: hi (remembered 1 prior turns)"


def test_resume_approval_callback_fallback(app_mod):
    app_mod.set_approval_callback(lambda name, args: True)
    result = app_mod.resume_agent("thing", "system", tools=["demo_delete"])
    assert result.tool_events[0]["status"] == "ok"


def test_resume_real_provider_tool_loop(app_mod, monkeypatch):
    set_provider(monkeypatch, "openai_compatible")
    calls = install_seq(
        app_mod,
        monkeypatch,
        [openai_tool_call("demo_delete", '{"target": "thing"}'), openai_text("deleted, done")],
    )
    result = app_mod.resume_agent(
        "delete it",
        "system",
        HISTORY,
        approved_tools={"demo_delete"},
        tools=["demo_delete"],
    )
    assert result.output == "deleted, done"
    assert result.tool_events[0]["status"] == "ok"
    assert calls[0][1]["messages"][:4] == [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "My name is Alex."},
        {"role": "assistant", "content": "Hello Alex."},
        {"role": "user", "content": "delete it"},
    ]
    assert calls[1][1]["messages"][-1] == {"role": "tool", "content": "deleted thing", "tool_call_id": "call-1"}


def test_resume_forwards_deadline_kwarg(app_mod, monkeypatch):
    set_provider(monkeypatch, "openai_compatible")
    calls = install_seq(app_mod, monkeypatch, [openai_text("never")])
    with pytest.raises(app_mod.ProviderError, match="total deadline exceeded"):
        app_mod.resume_agent("q", "system", deadline=time.monotonic() - 1)
    assert calls == []


def test_resume_rejects_unknown_and_duplicate_kwargs(app_mod):
    with pytest.raises(TypeError):
        app_mod.resume_agent("q", "system", bogus_kwarg=True)
    with pytest.raises(TypeError):
        app_mod.resume_agent("q", "system", approved_tools=set(), **{"approved_tools": set()})


# -------------------------------------------------------------------- _event
@pytest.mark.parametrize(
    "kwargs, expected",
    [
        ({}, {"text": "", "done": False, "type": "text"}),
        ({"text": "hi"}, {"text": "hi", "done": False, "type": "text"}),
        ({"done": True}, {"text": "", "done": True, "type": "text"}),
        ({"type_": "error"}, {"text": "", "done": False, "type": "error"}),
        ({"type_": "thinking"}, {"text": "", "done": False, "type": "thinking"}),
        (
            {"usage": {"input_tokens": 3}},
            {"text": "", "done": False, "type": "text", "usage": {"input_tokens": 3}},
        ),
        ({"usage": {}}, {"text": "", "done": False, "type": "text"}),  # falsy: omitted
        ({"usage": None}, {"text": "", "done": False, "type": "text"}),
        (
            {"tool_event": {"name": "echo", "status": "ok"}},
            {"text": "", "done": False, "type": "text", "tool_event": {"name": "echo", "status": "ok"}},
        ),
        ({"tool_event": {}}, {"text": "", "done": False, "type": "text"}),  # falsy: omitted
        (
            {
                "text": "hi",
                "usage": {"output_tokens": 1},
                "done": True,
                "type_": "tool_call",
                "tool_event": {"name": "echo"},
            },
            {
                "text": "hi",
                "done": True,
                "type": "tool_call",
                "usage": {"output_tokens": 1},
                "tool_event": {"name": "echo"},
            },
        ),
    ],
)
def test_event_shapes(app_mod, kwargs, expected):
    assert app_mod._event(**kwargs) == expected


def test_event_returns_fresh_dict(app_mod):
    first = app_mod._event("hi", usage={"input_tokens": 1})
    first["text"] = "mutated"
    first["extra"] = True
    assert app_mod._event("hi", usage={"input_tokens": 1}) == {
        "text": "hi",
        "done": False,
        "type": "text",
        "usage": {"input_tokens": 1},
    }


# ------------------------------------------------------------- stream payload
STREAM_ITEMS = [
    {"type": "text", "role": "user", "content": "My name is Alex."},
    {"type": "text", "role": "assistant", "content": "Hello Alex."},
    {"type": "tool_call", "id": "call-1", "name": "echo", "args": {"text": "hi"}},
    {"type": "tool_result", "id": "call-1", "name": "echo", "content": "hi"},
    {"type": "text", "role": "user", "content": "question"},
]


def stream_call(app_mod, monkeypatch, provider, items=None, tools=None, schema=None, deadline=None, **env):
    """Call _stream_payload against a fake transport; return (request, body, timeout, response)."""
    set_provider(monkeypatch, provider, **env)
    response = FakeStreamingResponse([b"data: [DONE]\n"])
    calls = []

    def _urlopen(request, timeout=None, **kwargs):
        calls.append((request, json.loads(request.data), timeout))
        return response

    monkeypatch.setattr(app_mod, "urlopen", _urlopen)
    selected = [app_mod.TOOLS[name] for name in tools] if tools else []
    returned = app_mod._stream_payload(
        provider,
        "system",
        STREAM_ITEMS if items is None else items,
        selected,
        schema,
        deadline,
    )
    assert returned is response
    assert len(calls) == 1
    request, body, timeout = calls[0]
    return request, body, timeout, response


def test_stream_payload_gemini_full(app_mod, monkeypatch):
    request, body, timeout, _ = stream_call(
        app_mod, monkeypatch, "gemini", tools=["echo"], schema=SCHEMA, MAX_TOKENS="77"
    )
    assert request.full_url == (
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-model:streamGenerateContent?alt=sse"
    )
    assert "gemini-key" not in request.full_url
    assert request.get_header("X-goog-api-key") == "gemini-key"
    assert request.get_header("Content-type") == "application/json"
    assert timeout == 60.0
    assert body == {
        "systemInstruction": {"parts": [{"text": "system"}]},
        "contents": [
            {"role": "user", "parts": [{"text": "My name is Alex."}]},
            {"role": "model", "parts": [{"text": "Hello Alex."}]},
            {"role": "model", "parts": [{"functionCall": {"name": "echo", "args": {"text": "hi"}}}]},
            {"role": "user", "parts": [{"functionResponse": {"name": "echo", "response": {"result": "hi"}}}]},
            {"role": "user", "parts": [{"text": "question"}]},
        ],
        "generationConfig": {
            "maxOutputTokens": 77,
            "responseMimeType": "application/json",
            "responseSchema": SCHEMA,
        },
        "tools": [
            {"functionDeclarations": [{"name": "echo", "description": "Echo text back", "parameters": ECHO_SCHEMA}]}
        ],
    }


def test_stream_payload_gemini_minimal_and_model_quoting(app_mod, monkeypatch):
    request, body, _, _ = stream_call(app_mod, monkeypatch, "gemini", items=[STREAM_ITEMS[-1]], MODEL="a/b c:d")
    # Model names are URL-quoted into the path, never interpolated raw.
    assert "/models/a%2Fb%20c%3Ad:streamGenerateContent?alt=sse" in request.full_url
    assert body == {
        "systemInstruction": {"parts": [{"text": "system"}]},
        "contents": [{"role": "user", "parts": [{"text": "question"}]}],
        "generationConfig": {"maxOutputTokens": 512},
    }


def test_stream_payload_gemini_missing_key(app_mod, monkeypatch):
    set_provider(monkeypatch, "gemini", GEMINI_API_KEY=None)
    with patch.object(app_mod, "urlopen", side_effect=AssertionError("no transport")):
        with pytest.raises(app_mod.ConfigError, match="GEMINI_API_KEY"):
            app_mod._stream_payload("gemini", "system", STREAM_ITEMS, [], None, None)


def test_stream_payload_claude_full(app_mod, monkeypatch):
    request, body, timeout, _ = stream_call(
        app_mod, monkeypatch, "claude", tools=["echo"], schema=SCHEMA, MAX_TOKENS="77"
    )
    assert request.full_url == "https://api.anthropic.com/v1/messages"
    assert "anthropic-key" not in request.full_url
    assert request.get_header("X-api-key") == "anthropic-key"
    assert request.get_header("Anthropic-version") == "2023-06-01"
    assert timeout == 60.0
    assert body == {
        "model": "claude-model",
        "max_tokens": 77,
        "system": "system",
        "stream": True,
        "messages": [
            {"role": "user", "content": "My name is Alex."},
            {"role": "assistant", "content": "Hello Alex."},
            {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "call-1", "name": "echo", "input": {"text": "hi"}}],
            },
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call-1", "content": "hi"}]},
            {"role": "user", "content": "question"},
        ],
        "output_config": {"format": {"type": "json_schema", "schema": SCHEMA}},
        "tools": [{"name": "echo", "description": "Echo text back", "input_schema": ECHO_SCHEMA}],
    }


def test_stream_payload_claude_minimal_and_missing_key(app_mod, monkeypatch):
    _, body, _, _ = stream_call(app_mod, monkeypatch, "claude", items=[STREAM_ITEMS[-1]])
    assert body == {
        "model": "claude-model",
        "max_tokens": 512,
        "system": "system",
        "stream": True,
        "messages": [{"role": "user", "content": "question"}],
    }
    set_provider(monkeypatch, "claude", ANTHROPIC_API_KEY=None)
    with patch.object(app_mod, "urlopen", side_effect=AssertionError("no transport")):
        with pytest.raises(app_mod.ConfigError, match="ANTHROPIC_API_KEY"):
            app_mod._stream_payload("claude", "system", STREAM_ITEMS, [], None, None)


def test_stream_payload_claude_model_env_precedence(app_mod, monkeypatch):
    _, body, _, _ = stream_call(app_mod, monkeypatch, "claude", CLAUDE_MODEL="claude-specific", MODEL="generic")
    assert body["model"] == "claude-specific"


def test_stream_payload_ollama_full_with_key(app_mod, monkeypatch):
    request, body, _, _ = stream_call(
        app_mod,
        monkeypatch,
        "ollama",
        tools=["echo"],
        schema=SCHEMA,
        MAX_TOKENS="77",
        OLLAMA_API_KEY="ollama-key",
        BASE_URL="https://ollama.example/api/",
    )
    assert request.full_url == "https://ollama.example/api/chat"  # trailing slash stripped
    assert request.get_header("Authorization") == "Bearer ollama-key"
    assert body == {
        "model": "ollama-model",
        "stream": True,
        "messages": [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "My name is Alex."},
            {"role": "assistant", "content": "Hello Alex."},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"type": "function", "id": "call-1", "function": {"name": "echo", "arguments": {"text": "hi"}}}
                ],
            },
            {"role": "tool", "content": "hi", "tool_name": "echo"},
            {"role": "user", "content": "question"},
        ],
        "options": {"num_predict": 77},
        "format": SCHEMA,
        "tools": [
            {
                "type": "function",
                "function": {"name": "echo", "description": "Echo text back", "parameters": ECHO_SCHEMA},
            }
        ],
    }


def test_stream_payload_ollama_minimal_no_key_default_base(app_mod, monkeypatch):
    request, body, _, _ = stream_call(app_mod, monkeypatch, "ollama", items=[STREAM_ITEMS[-1]])
    assert request.full_url == "http://localhost:11434/api/chat"
    assert request.get_header("Authorization") is None
    assert body == {
        "model": "ollama-model",
        "stream": True,
        "messages": [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "question"},
        ],
        "options": {"num_predict": 512},
    }


def test_stream_payload_openai_compatible_full_openai_base(app_mod, monkeypatch):
    # The "openai" route: openai_compatible pointed at api.openai.com.
    request, body, timeout, _ = stream_call(
        app_mod,
        monkeypatch,
        "openai_compatible",
        tools=["echo"],
        schema=SCHEMA,
        MAX_TOKENS="77",
        OPENAI_COMPATIBLE_API_KEY="sk-test",
        BASE_URL="https://api.openai.com/v1",
    )
    assert request.full_url == "https://api.openai.com/v1/chat/completions"
    assert "sk-test" not in request.full_url
    assert request.get_header("Authorization") == "Bearer sk-test"
    assert timeout == 60.0
    assert body == {
        "model": "openai_compatible-model",
        "max_tokens": 77,
        "stream": True,
        "stream_options": {"include_usage": True},
        "messages": [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "My name is Alex."},
            {"role": "assistant", "content": "Hello Alex."},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"type": "function", "id": "call-1", "function": {"name": "echo", "arguments": '{"text": "hi"}'}}
                ],
            },
            {"role": "tool", "content": "hi", "tool_call_id": "call-1"},
            {"role": "user", "content": "question"},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "agent_result", "schema": SCHEMA, "strict": True},
        },
        "tools": [
            {
                "type": "function",
                "function": {"name": "echo", "description": "Echo text back", "parameters": ECHO_SCHEMA},
            }
        ],
    }


def test_stream_payload_openai_compatible_minimal_no_key(app_mod, monkeypatch):
    request, body, _, _ = stream_call(app_mod, monkeypatch, "openai_compatible", items=[STREAM_ITEMS[-1]])
    assert request.full_url == "http://localhost:11434/v1/chat/completions"
    assert request.get_header("Authorization") is None
    assert body == {
        "model": "openai_compatible-model",
        "max_tokens": 512,
        "stream": True,
        "stream_options": {"include_usage": True},
        "messages": [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "question"},
        ],
    }


def test_stream_payload_unknown_provider_rejected(app_mod, monkeypatch):
    set_provider(monkeypatch, "openai_compatible")
    with patch.object(app_mod, "urlopen", side_effect=AssertionError("no transport")):
        with pytest.raises(ValueError, match="Unsupported PROVIDER"):
            app_mod._stream_payload("openai", "system", STREAM_ITEMS, [], None, None)


@pytest.mark.parametrize("provider", ["gemini", "claude", "ollama", "openai_compatible"])
def test_stream_payload_no_schema_no_tools_keys(app_mod, monkeypatch, provider):
    _, body, _, _ = stream_call(app_mod, monkeypatch, provider, items=[STREAM_ITEMS[-1]])
    assert "tools" not in body
    assert "format" not in body
    assert "output_config" not in body
    assert "response_format" not in body
    if provider == "gemini":
        assert body["generationConfig"] == {"maxOutputTokens": 512}


@pytest.mark.parametrize("provider", ["gemini", "claude", "ollama", "openai_compatible"])
def test_stream_payload_empty_schema_is_omitted(app_mod, monkeypatch, provider):
    _, body, _, _ = stream_call(app_mod, monkeypatch, provider, items=[STREAM_ITEMS[-1]], schema={})
    assert "format" not in body
    assert "output_config" not in body
    assert "response_format" not in body
    if provider == "gemini":
        assert "responseSchema" not in body["generationConfig"]


def test_stream_payload_deadline_bounds_timeout(app_mod, monkeypatch):
    _, _, timeout, _ = stream_call(app_mod, monkeypatch, "ollama", deadline=time.monotonic() + 5)
    assert 0 < timeout <= 5


def test_stream_payload_past_deadline_fails_before_transport(app_mod, monkeypatch):
    set_provider(monkeypatch, "ollama")
    with patch.object(app_mod, "urlopen", side_effect=AssertionError("no transport")):
        with pytest.raises(app_mod.ProviderError, match="total deadline exceeded"):
            app_mod._stream_payload("ollama", "system", STREAM_ITEMS, [], None, time.monotonic() - 1)


@pytest.mark.parametrize("value", ["0", "32769", "abc"])
def test_stream_payload_invalid_max_tokens(app_mod, monkeypatch, value):
    set_provider(monkeypatch, "ollama", MAX_TOKENS=value)
    with patch.object(app_mod, "urlopen", side_effect=AssertionError("no transport")):
        with pytest.raises(app_mod.ConfigError, match="MAX_TOKENS"):
            app_mod._stream_payload("ollama", "system", STREAM_ITEMS, [], None, None)


def test_stream_payload_multiple_tools_declared_in_order(app_mod, monkeypatch):
    _, body, _, _ = stream_call(app_mod, monkeypatch, "openai_compatible", tools=["echo", "get_time", "demo_delete"])
    assert [t["function"]["name"] for t in body["tools"]] == ["echo", "get_time", "demo_delete"]
    _, body, _, _ = stream_call(app_mod, monkeypatch, "gemini", tools=["echo", "get_time"])
    declarations = body["tools"][0]["functionDeclarations"]
    assert [d["name"] for d in declarations] == ["echo", "get_time"]
    assert declarations[1]["parameters"] == {"type": "object", "properties": {}, "additionalProperties": False}


# ------------------------------------------- SSE non-dict payloads (1023-24)
@pytest.mark.parametrize(
    "line", [b"data: [1, 2]\n", b'data: "text"\n', b"data: 42\n", b"data: null\n", b"data: true\n"]
)
def test_parse_sse_non_dict_payload_is_error_event(app_mod, line):
    events = list(app_mod._parse_sse_lines([line, b"data: [DONE]\n"], "claude"))
    assert events == [
        {"text": "", "done": False, "type": "error"},
        {"text": "", "done": True, "type": "text"},
    ]


def test_parse_sse_recovers_after_non_dict_payload(app_mod):
    lines = [
        b"data: [1, 2]\n",
        b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Hi"}}\n',
        "data: [DONE]\n",  # str lines are accepted too
    ]
    events = list(app_mod._parse_sse_lines(lines, "claude"))
    assert events == [
        {"text": "", "done": False, "type": "error"},
        {"text": "Hi", "done": False, "type": "text"},
        {"text": "", "done": True, "type": "text"},
    ]


# ------------------------------------------------------- stream_agent wiring
def test_stream_agent_openai_compatible_tools_schema_history(app_mod, monkeypatch):
    set_provider(monkeypatch, "openai_compatible", OPENAI_COMPATIBLE_API_KEY="sk-test")
    calls = []
    lines = [
        b'data: {"choices":[{"delta":{"content":"{\\"answer\\": \\"done\\"}"},'
        b'"finish_reason":"stop"}],"usage":{"prompt_tokens":4,"completion_tokens":2}}\n',
        b"data: [DONE]\n",
    ]

    def _urlopen(request, timeout=None, **kwargs):
        calls.append((request, json.loads(request.data), timeout))
        return FakeStreamingResponse(lines)

    monkeypatch.setattr(app_mod, "urlopen", _urlopen)
    events = list(app_mod.stream_agent("question", "system", HISTORY, output_schema=SCHEMA, tools=["echo"]))
    assert "".join(e["text"] for e in events) == '{"answer": "done"}'
    assert events[-1] == {"text": "", "done": True, "type": "text"}
    assert {"text": "", "done": False, "type": "usage", "usage": {"input_tokens": 4, "output_tokens": 2}} in events
    _, body, _ = calls[0]
    assert body["stream"] is True
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA
    assert [t["function"]["name"] for t in body["tools"]] == ["echo"]
    assert body["messages"] == [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "My name is Alex."},
        {"role": "assistant", "content": "Hello Alex."},
        {"role": "user", "content": "question"},
    ]


def test_stream_agent_mock_tool_event_then_text(app_mod):
    events = list(app_mod.stream_agent("hello tool", "system", tools=["echo"]))
    assert events[0] == {
        "text": "",
        "done": False,
        "type": "tool_call",
        "tool_event": {"name": "echo", "args": {"text": "hello tool"}, "status": "ok", "result": "hello tool"},
    }
    assert "".join(e["text"] for e in events) == "Mock tool echo result: hello tool"
    assert events[-1]["done"] is True
    assert events[-1]["usage"] == {"input_tokens": 2, "output_tokens": 6}


def test_stream_agent_mock_denied_tool_and_schema(app_mod):
    events = list(app_mod.stream_agent("thing", "system", tools=["demo_delete"], output_schema=SCHEMA))
    assert events[0]["type"] == "tool_call"
    assert events[0]["tool_event"]["status"] == "denied"
    text = "".join(e["text"] for e in events)
    assert json.loads(text) == {"answer": "Mock tool demo_delete denied: approval required"}
    assert events[-1]["done"] is True


def test_registry_and_callback_restored_after_custom_registration(app_mod):
    # The autouse fixture snapshots TOOLS/callback; a tool registered by an
    # earlier test (cov_dict/cov_boom/cov_wipe/cov_count) must not leak here.
    assert set(app_mod.TOOLS) == {"echo", "get_time", "demo_delete"}
    assert app_mod._approval_callback is None
