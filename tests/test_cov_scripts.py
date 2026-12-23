"""Coverage tests for scripts/: benchmark_providers, hash_api_key,
verify_provider_contracts.

Scripts are loaded by file path (same approach as test_scripts.py).
No live provider calls: app.stream_agent is always replaced with a fake,
clocks are faked for exact latency values, and env/argv/stdin are
monkeypatched so every assertion is deterministic.
"""

import argparse
import hashlib
import importlib.util
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_module(name, relative_path):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve their module by name
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def benchmark():
    return load_module("cov_benchmark_providers", "scripts/benchmark_providers.py")


@pytest.fixture(scope="module")
def hash_key():
    return load_module("cov_hash_api_key", "scripts/hash_api_key.py")


@pytest.fixture(scope="module")
def contracts():
    return load_module("cov_verify_provider_contracts", "scripts/verify_provider_contracts.py")


def fake_clock(monkeypatch, benchmark, values):
    """Replace perf_counter with a fixed sequence (seconds)."""
    ticks = iter(values)
    monkeypatch.setattr(benchmark.time, "perf_counter", lambda: next(ticks))


# ---------------------------------------------------------------------------
# benchmark_providers: env_bool / configured / Result / iterations
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["1", "true", "TRUE", " True ", "yes", "YES", "on", "On"])
def test_env_bool_true_values(benchmark, monkeypatch, value):
    monkeypatch.setenv("COV_FLAG", value)
    assert benchmark.env_bool("COV_FLAG") is True


@pytest.mark.parametrize("value", ["0", "false", "FALSE", "no", "off", "", "  ", "2", "enabled", "y"])
def test_env_bool_false_values(benchmark, monkeypatch, value):
    monkeypatch.setenv("COV_FLAG", value)
    assert benchmark.env_bool("COV_FLAG") is False


def test_env_bool_unset(benchmark, monkeypatch):
    monkeypatch.delenv("COV_FLAG", raising=False)
    assert benchmark.env_bool("COV_FLAG") is False


def test_configured_all_providers(benchmark, monkeypatch):
    for name in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "BASE_URL", "OLLAMA_BENCHMARK"):
        monkeypatch.delenv(name, raising=False)
    assert benchmark.configured("mock") is True
    assert benchmark.configured("gemini") is False
    assert benchmark.configured("claude") is False
    assert benchmark.configured("ollama") is False
    assert benchmark.configured("openai_compatible") is False
    assert benchmark.configured("unknown") is False
    assert benchmark.configured("") is False

    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    assert benchmark.configured("gemini") is True
    assert benchmark.configured("claude") is True
    # Empty key counts as unconfigured.
    monkeypatch.setenv("GEMINI_API_KEY", "")
    assert benchmark.configured("gemini") is False

    # ollama: explicit opt-in flag OR a base URL.
    monkeypatch.setenv("OLLAMA_BENCHMARK", "true")
    assert benchmark.configured("ollama") is True
    assert benchmark.configured("openai_compatible") is False
    monkeypatch.setenv("OLLAMA_BENCHMARK", "false")
    assert benchmark.configured("ollama") is False
    monkeypatch.setenv("BASE_URL", "http://localhost:11434")
    assert benchmark.configured("ollama") is True
    assert benchmark.configured("openai_compatible") is True
    monkeypatch.setenv("BASE_URL", "")
    assert benchmark.configured("ollama") is False
    assert benchmark.configured("openai_compatible") is False


def test_result_defaults(benchmark):
    result = benchmark.Result("mock", 3, "skipped")
    assert result.time_to_first_token_ms is None
    assert result.total_latency_ms is None
    assert result.output_chars == 0
    assert result.input_tokens is None
    assert result.output_tokens is None
    assert result.error is None


@pytest.mark.parametrize("value,expected", [("1", 1), ("20", 20), ("7", 7)])
def test_iterations_valid(benchmark, value, expected):
    assert benchmark.iterations(value) == expected


@pytest.mark.parametrize("value", ["0", "21", "-1", "100"])
def test_iterations_out_of_range(benchmark, value):
    with pytest.raises(argparse.ArgumentTypeError, match=r"^iterations must be 1\.\.20$"):
        benchmark.iterations(value)


@pytest.mark.parametrize("value", ["abc", "1.5", ""])
def test_iterations_non_integer(benchmark, value):
    with pytest.raises(ValueError):
        benchmark.iterations(value)


# ---------------------------------------------------------------------------
# benchmark_providers: run_once (stream_agent always faked)
# ---------------------------------------------------------------------------


def test_run_once_success_exact(benchmark, monkeypatch):
    seen = {}

    def fake_stream(prompt, system):
        seen["prompt"] = prompt
        seen["system"] = system
        seen["provider_env"] = benchmark.os.environ.get("PROVIDER")
        yield {"type": "token", "text": "Hel", "usage": {"input_tokens": 11, "output_tokens": None}}
        yield {"type": "token", "text": "lo", "usage": {"output_tokens": 5}}
        yield {"type": "done", "text": "", "usage": None}

    monkeypatch.setattr(benchmark.app, "stream_agent", fake_stream)
    monkeypatch.delenv("PROVIDER", raising=False)
    # started=10.0, first text at 10.25, ended=10.5
    fake_clock(monkeypatch, benchmark, [10.0, 10.25, 10.5])
    result = benchmark.run_once("mock", "say hello", 2)
    assert result == benchmark.Result(
        provider="mock",
        iteration=2,
        status="ok",
        time_to_first_token_ms=250.0,
        total_latency_ms=500.0,
        output_chars=5,
        input_tokens=11,
        output_tokens=5,
        error=None,
    )
    assert seen == {
        "prompt": "say hello",
        "system": "Answer concisely for a latency benchmark.",
        "provider_env": "mock",
    }
    # PROVIDER was unset before and is removed again afterwards.
    assert "PROVIDER" not in benchmark.os.environ


def test_run_once_restores_previous_provider(benchmark, monkeypatch):
    monkeypatch.setattr(benchmark.app, "stream_agent", lambda p, s: iter([{"text": "x"}]))
    monkeypatch.setenv("PROVIDER", "claude")
    fake_clock(monkeypatch, benchmark, [0.0, 0.1, 0.2])
    result = benchmark.run_once("gemini", "hi", 1)
    assert result.status == "ok"
    assert benchmark.os.environ["PROVIDER"] == "claude"


def test_run_once_prompt_token_fallback_names(benchmark, monkeypatch):
    events = [{"text": "abcd", "usage": {"prompt_tokens": 7, "completion_tokens": 3}}]
    monkeypatch.setattr(benchmark.app, "stream_agent", lambda p, s: iter(events))
    fake_clock(monkeypatch, benchmark, [1.0, 1.1, 1.3])
    result = benchmark.run_once("ollama", "hi", 1)
    assert result.input_tokens == 7
    assert result.output_tokens == 3
    assert result.output_chars == 4
    assert result.time_to_first_token_ms == 100.0
    assert result.total_latency_ms == 300.0


def test_run_once_no_text_means_no_ttft(benchmark, monkeypatch):
    events = [{"type": "done", "text": ""}, {"type": "done"}]
    monkeypatch.setattr(benchmark.app, "stream_agent", lambda p, s: iter(events))
    fake_clock(monkeypatch, benchmark, [2.0, 2.4])  # started, ended only
    result = benchmark.run_once("mock", "hi", 1)
    assert result.status == "ok"
    assert result.time_to_first_token_ms is None
    assert result.total_latency_ms == 400.0
    assert result.output_chars == 0
    assert result.input_tokens is None
    assert result.output_tokens is None


def test_run_once_empty_stream(benchmark, monkeypatch):
    monkeypatch.setattr(benchmark.app, "stream_agent", lambda p, s: iter([]))
    fake_clock(monkeypatch, benchmark, [0.0, 0.05])
    result = benchmark.run_once("mock", "hi", 9)
    assert result == benchmark.Result("mock", 9, "ok", None, 50.0, 0, None, None, None)


@pytest.mark.parametrize("event_type", ["error", "refusal"])
def test_run_once_error_event(benchmark, monkeypatch, event_type):
    events = [{"text": "partial"}, {"type": event_type, "text": "secret detail"}]
    monkeypatch.setattr(benchmark.app, "stream_agent", lambda p, s: iter(events))
    monkeypatch.setenv("PROVIDER", "gemini")
    fake_clock(monkeypatch, benchmark, [0.0, 0.1, 0.3])  # started, first, ended
    result = benchmark.run_once("mock", "hi", 1)
    assert result == benchmark.Result("mock", 1, "error", None, 300.0, 0, None, None, "provider error (ProviderError)")
    assert "secret detail" not in (result.error or "")
    assert benchmark.os.environ["PROVIDER"] == "gemini"


def test_run_once_exception_is_sanitized(benchmark, monkeypatch):
    def boom(prompt, system):
        raise RuntimeError("api key sk-secret leaked in message")
        yield  # pragma: no cover - makes this a generator

    monkeypatch.setattr(benchmark.app, "stream_agent", boom)
    monkeypatch.delenv("PROVIDER", raising=False)
    fake_clock(monkeypatch, benchmark, [5.0, 5.125])
    result = benchmark.run_once("claude", "hi", 4)
    assert result == benchmark.Result("claude", 4, "error", None, 125.0, 0, None, None, "provider error (RuntimeError)")
    assert "sk-secret" not in (result.error or "")
    assert "PROVIDER" not in benchmark.os.environ


# ---------------------------------------------------------------------------
# benchmark_providers: main
# ---------------------------------------------------------------------------


def run_benchmark_main(benchmark, monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["benchmark_providers.py", *argv])
    return benchmark.main()


def test_main_mock_iterations_and_output_file(benchmark, monkeypatch, tmp_path, capsys):
    calls = []

    def fake_run_once(provider, prompt, iteration):
        calls.append((provider, prompt, iteration))
        return benchmark.Result(provider, iteration, "ok", 1.5, 2.5, 10, 3, 4, None)

    monkeypatch.setattr(benchmark, "run_once", fake_run_once)
    out = tmp_path / "results.json"
    code = run_benchmark_main(
        benchmark, monkeypatch, ["--providers", "mock", "--iterations", "2", "--prompt", "ping", "--output", str(out)]
    )
    assert code == 0
    assert calls == [("mock", "ping", 1), ("mock", "ping", 2)]
    expected = [
        {
            "provider": "mock",
            "iteration": 1,
            "status": "ok",
            "time_to_first_token_ms": 1.5,
            "total_latency_ms": 2.5,
            "output_chars": 10,
            "input_tokens": 3,
            "output_tokens": 4,
            "error": None,
        },
        {
            "provider": "mock",
            "iteration": 2,
            "status": "ok",
            "time_to_first_token_ms": 1.5,
            "total_latency_ms": 2.5,
            "output_chars": 10,
            "input_tokens": 3,
            "output_tokens": 4,
            "error": None,
        },
    ]
    printed = capsys.readouterr().out
    assert json.loads(printed) == expected
    assert printed == json.dumps(expected, indent=2) + "\n"
    assert out.read_text(encoding="utf-8") == json.dumps(expected, indent=2) + "\n"


def test_main_skips_unconfigured_and_dedupes(benchmark, monkeypatch, capsys):
    for name in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "BASE_URL", "OLLAMA_BENCHMARK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        benchmark, "run_once", lambda p, prompt, i: benchmark.Result(p, i, "ok", None, 1.0, 2, None, None, None)
    )
    code = run_benchmark_main(
        benchmark, monkeypatch, ["--providers", " mock , gemini ,, mock ,claude ", "--iterations", "1"]
    )
    assert code == 0
    results = json.loads(capsys.readouterr().out)
    assert [(r["provider"], r["iteration"], r["status"]) for r in results] == [
        ("mock", 1, "ok"),
        ("gemini", 0, "skipped"),
        ("claude", 0, "skipped"),
    ]
    assert results[1]["error"] == "provider credentials or endpoint not configured"
    assert results[2]["error"] == "provider credentials or endpoint not configured"


def test_main_defaults_all_skipped(benchmark, monkeypatch, capsys):
    for name in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "BASE_URL", "OLLAMA_BENCHMARK"):
        monkeypatch.delenv(name, raising=False)
    code = run_benchmark_main(benchmark, monkeypatch, [])
    assert code == 0
    results = json.loads(capsys.readouterr().out)
    assert [r["provider"] for r in results] == ["claude", "gemini", "ollama", "openai_compatible"]
    assert all(r["status"] == "skipped" and r["iteration"] == 0 for r in results)


def test_main_empty_providers(benchmark, monkeypatch, capsys):
    code = run_benchmark_main(benchmark, monkeypatch, ["--providers", " , ,"])
    assert code == 0
    assert capsys.readouterr().out == "[]\n"


def test_main_error_result_returns_1(benchmark, monkeypatch, capsys):
    monkeypatch.setattr(
        benchmark,
        "run_once",
        lambda p, prompt, i: benchmark.Result(p, i, "error", None, 1.0, 0, None, None, "provider error (RuntimeError)"),
    )
    code = run_benchmark_main(benchmark, monkeypatch, ["--providers", "mock"])
    assert code == 1
    results = json.loads(capsys.readouterr().out)
    assert results[0]["status"] == "error"


def test_main_unknown_provider_exits_2(benchmark, monkeypatch, capsys):
    with pytest.raises(SystemExit) as excinfo:
        run_benchmark_main(benchmark, monkeypatch, ["--providers", "mock,bogus,also-bad"])
    assert excinfo.value.code == 2
    assert "unknown provider(s): bogus, also-bad" in capsys.readouterr().err


def test_main_prompt_too_long_exits_2(benchmark, monkeypatch, capsys):
    with pytest.raises(SystemExit) as excinfo:
        run_benchmark_main(benchmark, monkeypatch, ["--prompt", "x" * 32001])
    assert excinfo.value.code == 2
    assert "prompt too long" in capsys.readouterr().err


def test_main_prompt_at_limit_ok(benchmark, monkeypatch, capsys):
    monkeypatch.setattr(
        benchmark,
        "run_once",
        lambda p, prompt, i: benchmark.Result(p, i, "ok", None, 1.0, len(prompt), None, None, None),
    )
    code = run_benchmark_main(benchmark, monkeypatch, ["--providers", "mock", "--prompt", "x" * 32000])
    assert code == 0
    assert json.loads(capsys.readouterr().out)[0]["output_chars"] == 32000


@pytest.mark.parametrize("argv", [["--iterations", "0"], ["--iterations", "21"], ["--iterations", "abc"], ["--nope"]])
def test_main_bad_args_exit_2(benchmark, monkeypatch, capsys, argv):
    with pytest.raises(SystemExit) as excinfo:
        run_benchmark_main(benchmark, monkeypatch, argv)
    assert excinfo.value.code == 2
    assert capsys.readouterr().err  # argparse explains on stderr


def test_main_end_to_end_with_fake_stream(benchmark, monkeypatch, capsys):
    monkeypatch.setattr(
        benchmark.app,
        "stream_agent",
        lambda p, s: iter([{"text": "hello", "usage": {"input_tokens": 2, "output_tokens": 1}}]),
    )
    fake_clock(monkeypatch, benchmark, [0.0, 0.01, 0.02])
    code = run_benchmark_main(benchmark, monkeypatch, ["--providers", "mock", "--prompt", "hi"])
    assert code == 0
    assert json.loads(capsys.readouterr().out) == [
        {
            "provider": "mock",
            "iteration": 1,
            "status": "ok",
            "time_to_first_token_ms": 10.0,
            "total_latency_ms": 20.0,
            "output_chars": 5,
            "input_tokens": 2,
            "output_tokens": 1,
            "error": None,
        }
    ]


# ---------------------------------------------------------------------------
# hash_api_key
# ---------------------------------------------------------------------------


class FakeStdin(io.StringIO):
    def __init__(self, text, tty=False):
        super().__init__(text)
        self._tty = tty

    def isatty(self):
        return self._tty


def run_hash_main(hash_key, monkeypatch, stdin_text="", tty=False, argv=(), getpass_value=None):
    monkeypatch.setattr(sys, "argv", ["hash_api_key.py", *argv])
    monkeypatch.setattr(sys, "stdin", FakeStdin(stdin_text, tty=tty))
    if getpass_value is not None:
        prompts = []

        def fake_getpass(prompt=""):
            prompts.append(prompt)
            return getpass_value

        monkeypatch.setattr(hash_key, "getpass", SimpleNamespace(getpass=fake_getpass))
        return hash_key.main(), prompts
    return hash_key.main(), None


def test_hash_stdin_exact(hash_key, monkeypatch, capsys):
    code, _ = run_hash_main(hash_key, monkeypatch, stdin_text="my-secret-key\n")
    assert code == 0
    out = capsys.readouterr()
    assert out.out == hashlib.sha256(b"my-secret-key").hexdigest() + "\n"
    assert out.err == ""
    assert "my-secret-key" not in out.out


@pytest.mark.parametrize(
    "stdin_text,key",
    [
        ("key-with-crlf\r\n", b"key-with-crlf"),
        ("no-newline", b"no-newline"),
        ("  spaced key  \n", b"  spaced key  "),  # only \r\n stripped, spaces kept
        ("multi\nline\n", b"multi\nline"),
    ],
)
def test_hash_stdin_stripping(hash_key, monkeypatch, capsys, stdin_text, key):
    code, _ = run_hash_main(hash_key, monkeypatch, stdin_text=stdin_text)
    assert code == 0
    assert capsys.readouterr().out == hashlib.sha256(key).hexdigest() + "\n"


@pytest.mark.parametrize("stdin_text", ["", "\n", "\r\n"])
def test_hash_empty_stdin_returns_2(hash_key, monkeypatch, capsys, stdin_text):
    code, _ = run_hash_main(hash_key, monkeypatch, stdin_text=stdin_text)
    assert code == 2
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err == "error: empty API key\n"


def test_hash_tty_uses_getpass(hash_key, monkeypatch, capsys):
    code, prompts = run_hash_main(hash_key, monkeypatch, stdin_text="ignored\n", tty=True, getpass_value="tty-key")
    assert code == 0
    assert prompts == ["API key: "]
    assert capsys.readouterr().out == hashlib.sha256(b"tty-key").hexdigest() + "\n"


def test_hash_tty_empty_getpass_returns_2(hash_key, monkeypatch, capsys):
    code, prompts = run_hash_main(hash_key, monkeypatch, tty=True, getpass_value="")
    assert code == 2
    assert prompts == ["API key: "]
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err == "error: empty API key\n"


def test_hash_key_in_argv_rejected(hash_key, monkeypatch, capsys):
    with pytest.raises(SystemExit) as excinfo:
        run_hash_main(hash_key, monkeypatch, stdin_text="k\n", argv=["my-secret-key"])
    assert excinfo.value.code == 2
    assert "unrecognized arguments: my-secret-key" in capsys.readouterr().err


def test_hash_help_exits_0(hash_key, monkeypatch, capsys):
    with pytest.raises(SystemExit) as excinfo:
        run_hash_main(hash_key, monkeypatch, argv=["--help"])
    assert excinfo.value.code == 0
    assert "SHA-256" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# verify_provider_contracts: helpers and payload builders
# ---------------------------------------------------------------------------


def test_check_pass_and_fail(contracts):
    assert contracts.check(True, "unused") is None
    with pytest.raises(contracts.ContractError, match="^boom$"):
        contracts.check(False, "boom")


def test_payload_builders_exact_shape(contracts):
    claude = contracts.claude_payload()
    assert claude["model"] == "claude-test"
    assert claude["max_tokens"] == 256
    assert claude["tools"] == [
        {
            "name": "get_weather",
            "description": "Return current weather for a city.",
            "input_schema": contracts.NEUTRAL_TOOL["parameters"],
        }
    ]
    assert claude["output_config"]["format"] == {"type": "json_schema", "schema": contracts.NEUTRAL_SCHEMA}
    assert claude["messages"] == [{"role": "user", "content": "What is the weather?"}]

    gemini = contracts.gemini_payload()
    assert gemini["tools"][0]["functionDeclarations"][0]["name"] == "get_weather"
    assert gemini["generationConfig"] == {
        "responseMimeType": "application/json",
        "responseSchema": contracts.NEUTRAL_SCHEMA,
    }
    assert gemini["contents"] == [{"role": "user", "parts": [{"text": "What is the weather?"}]}]

    ollama = contracts.ollama_payload()
    assert ollama["model"] == "gemma4:e4b"
    assert ollama["stream"] is False
    assert ollama["format"] is contracts.NEUTRAL_SCHEMA
    assert ollama["tools"][0]["function"]["name"] == "get_weather"

    openai = contracts.openai_compatible_payload()
    assert openai["model"] == "local-model"
    assert openai["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "agent_result", "schema": contracts.NEUTRAL_SCHEMA, "strict": True},
    }
    assert openai["tools"][0]["type"] == "function"


def test_require_dict_and_list(contracts):
    assert contracts._require_dict({"a": 1}, "thing") == {"a": 1}
    for bad in (None, [], "x", 42):
        with pytest.raises(contracts.ContractError, match="^malformed thing: expected object$"):
            contracts._require_dict(bad, "thing")
    assert contracts._require_list([1], "items") == [1]
    for bad in (None, [], {}, "x"):
        with pytest.raises(contracts.ContractError, match="^malformed items: expected non-empty array$"):
            contracts._require_list(bad, "items")


@pytest.mark.parametrize(
    "name,args,expected",
    [
        ("get_weather", {"city": "London"}, ("get_weather", {"city": "London"})),
        ("get_weather", '{"city": "London"}', ("get_weather", {"city": "London"})),
        ("get_weather", "", ("get_weather", {})),
        ("get_weather", "{}", ("get_weather", {})),
    ],
)
def test_tool_result_ok(contracts, name, args, expected):
    assert contracts._tool_result(name, args) == expected


@pytest.mark.parametrize(
    "name,args,message",
    [
        (None, {}, "malformed tool call: missing name"),
        ("", {}, "malformed tool call: missing name"),
        (42, {}, "malformed tool call: missing name"),
        ("get_weather", "not-json", "malformed tool call: arguments are not JSON"),
        ("get_weather", "[1, 2]", "malformed tool call: arguments must be an object"),
        ("get_weather", 42, "malformed tool call: arguments must be an object"),
        ("get_weather", None, "malformed tool call: arguments must be an object"),
        ("get_weather", ["city"], "malformed tool call: arguments must be an object"),
    ],
)
def test_tool_result_malformed(contracts, name, args, message):
    with pytest.raises(contracts.ContractError) as excinfo:
        contracts._tool_result(name, args)
    assert str(excinfo.value) == message


# ---------------------------------------------------------------------------
# verify_provider_contracts: parsers
# ---------------------------------------------------------------------------


def test_parse_claude(contracts):
    ok = {
        "content": [
            {"type": "text", "text": "hi"},
            {"type": "tool_use", "name": "get_weather", "input": {"city": "London"}},
        ]
    }
    assert contracts.parse_claude_tool_call(ok) == ("get_weather", {"city": "London"})
    for bad, message in [
        ("nope", "malformed claude response: expected object"),
        ({}, "malformed claude content: expected non-empty array"),
        ({"content": "nope"}, "malformed claude content: expected non-empty array"),
        ({"content": []}, "malformed claude content: expected non-empty array"),
        ({"content": [{"type": "text", "text": "hi"}, "junk"]}, "claude response has no tool_use block"),
        ({"content": [{"type": "tool_use", "input": {"city": "London"}}]}, "malformed tool call: missing name"),
        (
            {"content": [{"type": "tool_use", "name": "get_weather", "input": "London"}]},
            "malformed tool call: arguments are not JSON",
        ),
    ]:
        with pytest.raises(contracts.ContractError) as excinfo:
            contracts.parse_claude_tool_call(bad)
        assert str(excinfo.value) == message


def test_parse_gemini(contracts):
    ok = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"thought": True, "text": "thinking"},
                        {"functionCall": {"name": "get_weather", "args": {"city": "London"}}},
                    ]
                }
            }
        ]
    }
    assert contracts.parse_gemini_tool_call(ok) == ("get_weather", {"city": "London"})
    for bad, message in [
        (None, "malformed gemini response: expected object"),
        ({}, "malformed gemini candidates: expected non-empty array"),
        ({"candidates": []}, "malformed gemini candidates: expected non-empty array"),
        ({"candidates": ["nope"]}, "malformed gemini candidate: expected object"),
        ({"candidates": [{}]}, "malformed gemini content: expected object"),
        ({"candidates": [{"content": {}}]}, "malformed gemini parts: expected non-empty array"),
        ({"candidates": [{"content": {"parts": [{"text": "hi"}]}}]}, "gemini response has no functionCall part"),
        # A thought part carrying a functionCall is skipped, not returned.
        (
            {
                "candidates": [
                    {"content": {"parts": [{"thought": True, "functionCall": {"name": "get_weather", "args": {}}}]}}
                ]
            },
            "gemini response has no functionCall part",
        ),
        (
            {"candidates": [{"content": {"parts": [{"functionCall": {"args": {}}}]}}]},
            "malformed tool call: missing name",
        ),
        (
            {"candidates": [{"content": {"parts": [{"functionCall": {"name": "get_weather", "args": 42}}]}}]},
            "malformed tool call: arguments must be an object",
        ),
    ]:
        with pytest.raises(contracts.ContractError) as excinfo:
            contracts.parse_gemini_tool_call(bad)
        assert str(excinfo.value) == message


def test_parse_ollama(contracts):
    ok = {"message": {"tool_calls": [{"function": {"name": "get_weather", "arguments": {"city": "London"}}}]}}
    assert contracts.parse_ollama_tool_call(ok) == ("get_weather", {"city": "London"})
    # String-encoded arguments are also accepted.
    ok_str = {"message": {"tool_calls": [{"function": {"name": "get_weather", "arguments": '{"city": "London"}'}}]}}
    assert contracts.parse_ollama_tool_call(ok_str) == ("get_weather", {"city": "London"})
    for bad, message in [
        ([], "malformed ollama response: expected object"),
        ({}, "malformed ollama message: expected object"),
        ({"message": {}}, "malformed ollama tool_calls: expected non-empty array"),
        ({"message": {"tool_calls": []}}, "malformed ollama tool_calls: expected non-empty array"),
        ({"message": {"tool_calls": ["nope"]}}, "malformed ollama tool call: expected object"),
        ({"message": {"tool_calls": [{}]}}, "malformed ollama function: expected object"),
        ({"message": {"tool_calls": [{"function": {"arguments": {}}}]}}, "malformed tool call: missing name"),
        (
            {"message": {"tool_calls": [{"function": {"name": "get_weather", "arguments": 42}}]}},
            "malformed tool call: arguments must be an object",
        ),
    ]:
        with pytest.raises(contracts.ContractError) as excinfo:
            contracts.parse_ollama_tool_call(bad)
        assert str(excinfo.value) == message


def test_parse_openai(contracts):
    ok = {
        "choices": [
            {"message": {"tool_calls": [{"function": {"name": "get_weather", "arguments": '{"city": "London"}'}}]}}
        ]
    }
    assert contracts.parse_openai_tool_call(ok) == ("get_weather", {"city": "London"})
    for bad, message in [
        ("nope", "malformed openai response: expected object"),
        ({}, "malformed openai choices: expected non-empty array"),
        ({"choices": []}, "malformed openai choices: expected non-empty array"),
        ({"choices": ["nope"]}, "malformed openai choice: expected object"),
        ({"choices": [{}]}, "malformed openai message: expected object"),
        ({"choices": [{"message": {"refusal": "no"}}]}, "openai response is a refusal, not a tool call"),
        ({"choices": [{"message": {}}]}, "malformed openai tool_calls: expected non-empty array"),
        ({"choices": [{"message": {"tool_calls": ["nope"]}}]}, "malformed openai tool call: expected object"),
        ({"choices": [{"message": {"tool_calls": [{}]}}]}, "malformed openai function: expected object"),
        (
            {
                "choices": [
                    {"message": {"tool_calls": [{"function": {"name": "get_weather", "arguments": "not-json"}}]}}
                ]
            },
            "malformed tool call: arguments are not JSON",
        ),
        (
            {"choices": [{"message": {"tool_calls": [{"function": {"arguments": "{}"}}]}}]},
            "malformed tool call: missing name",
        ),
    ]:
        with pytest.raises(contracts.ContractError) as excinfo:
            contracts.parse_openai_tool_call(bad)
        assert str(excinfo.value) == message


# ---------------------------------------------------------------------------
# verify_provider_contracts: check_schema / run_case / main
# ---------------------------------------------------------------------------


def test_check_schema_ok(contracts):
    assert contracts.check_schema(contracts.claude_payload(), ("output_config", "format", "schema")) is None
    assert contracts.check_schema({"format": contracts.NEUTRAL_SCHEMA}, ("format",)) is None


@pytest.mark.parametrize(
    "payload,path,message",
    [
        ({"format": {"type": "string", "required": ["answer", "sources"]}}, ("format",), "schema type must be object"),
        ({"format": {"type": "object", "required": ["answer"]}}, ("format",), "schema required fields mismatch"),
        ({"format": {"type": "object"}}, ("format",), "schema required fields mismatch"),
        ({}, ("format",), "malformed schema: expected object"),
        ({"format": "nope"}, ("format",), "malformed schema: expected object"),
        ({"a": "nope"}, ("a", "b"), "malformed payload: expected object"),
        ("nope", ("format",), "malformed payload: expected object"),
    ],
)
def test_check_schema_malformed(contracts, payload, path, message):
    with pytest.raises(contracts.ContractError) as excinfo:
        contracts.check_schema(payload, path)
    assert str(excinfo.value) == message


def test_run_case_success_exact_output(contracts, capsys):
    contracts.run_case(
        "claude",
        contracts.claude_payload,
        ("output_config", "format", "schema"),
        contracts.parse_claude_tool_call,
        {"content": [{"type": "tool_use", "name": "get_weather", "input": {"city": "London"}}]},
        [{}, {"content": "nope"}],
    )
    assert capsys.readouterr().out == ("PASS claude: schema + tool round-trip, 2 malformed cases rejected\n")


def test_run_case_tool_name_mismatch(contracts):
    with pytest.raises(contracts.ContractError, match="^x: tool name mismatch$"):
        contracts.run_case(
            "x",
            contracts.ollama_payload,
            ("format",),
            contracts.parse_ollama_tool_call,
            {"message": {"tool_calls": [{"function": {"name": "other_tool", "arguments": {"city": "London"}}}]}},
            [],
        )


def test_run_case_tool_args_mismatch(contracts):
    with pytest.raises(contracts.ContractError, match="^x: tool args mismatch$"):
        contracts.run_case(
            "x",
            contracts.ollama_payload,
            ("format",),
            contracts.parse_ollama_tool_call,
            {"message": {"tool_calls": [{"function": {"name": "get_weather", "arguments": {"city": "Paris"}}}]}},
            [],
        )


def test_run_case_malformed_accepted_is_failure(contracts):
    good = {"message": {"tool_calls": [{"function": {"name": "get_weather", "arguments": {"city": "London"}}}]}}
    with pytest.raises(contracts.ContractError) as excinfo:
        contracts.run_case(
            "ollama", contracts.ollama_payload, ("format",), contracts.parse_ollama_tool_call, good, [good]
        )
    assert str(excinfo.value).startswith("ollama: malformed payload was accepted: ")


def test_run_case_schema_failure_propagates(contracts):
    with pytest.raises(contracts.ContractError, match="^schema type must be object$"):
        contracts.run_case(
            "x",
            lambda: {"format": {"type": "string", "required": ["answer", "sources"]}},
            ("format",),
            contracts.parse_ollama_tool_call,
            {},
            [],
        )


def test_contracts_main_success_exact_output(contracts, capsys):
    assert contracts.main() == 0
    out = capsys.readouterr()
    assert out.err == ""
    assert out.out == (
        "PASS claude: schema + tool round-trip, 5 malformed cases rejected\n"
        "PASS gemini: schema + tool round-trip, 5 malformed cases rejected\n"
        "PASS ollama: schema + tool round-trip, 5 malformed cases rejected\n"
        "PASS openai_compatible: schema + tool round-trip, 5 malformed cases rejected\n"
        "PASS structured: non-JSON output is detectable\n"
        "PASS provider matrix: 4 providers verified; no network requests made\n"
    )


def test_contracts_main_failure_returns_1(contracts, monkeypatch, capsys):
    original_builder = contracts.claude_payload

    def bad_builder():
        payload = original_builder()
        payload["output_config"]["format"]["schema"] = {"type": "string", "required": []}
        return payload

    monkeypatch.setattr(contracts, "claude_payload", bad_builder)
    assert contracts.main() == 1
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err == "FAIL schema type must be object\n"


def test_contracts_main_parser_failure_returns_1(contracts, monkeypatch, capsys):
    def bad_parser(response):
        raise contracts.ContractError("gemini response has no functionCall part")

    monkeypatch.setattr(contracts, "parse_gemini_tool_call", bad_parser)
    assert contracts.main() == 1
    out = capsys.readouterr()
    # Claude case passed and printed before the gemini failure.
    assert out.out == "PASS claude: schema + tool round-trip, 5 malformed cases rejected\n"
    assert out.err == "FAIL gemini response has no functionCall part\n"


def test_contracts_main_structured_non_json_accepted_fails(contracts, monkeypatch, capsys):
    real_loads = json.loads

    def fake_loads(text, *args, **kwargs):
        if text == "the answer is London":
            return {"answer": "London"}  # pretend prose parsed: must be caught
        return real_loads(text, *args, **kwargs)

    monkeypatch.setattr(contracts.json, "loads", fake_loads)
    assert contracts.main() == 1
    out = capsys.readouterr()
    assert "PASS structured" not in out.out
    assert out.err == "FAIL structured: non-JSON output was accepted\n"
