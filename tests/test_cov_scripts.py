"""Coverage tests for scripts/: hash_api_key, verify_provider_contracts.
No live provider calls: env/argv/stdin are monkeypatched so every
assertion is deterministic.
"""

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
def hash_key():
    return load_module("cov_hash_api_key", "scripts/hash_api_key.py")


@pytest.fixture(scope="module")
def contracts():
    return load_module("cov_verify_provider_contracts", "scripts/verify_provider_contracts.py")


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
