#!/usr/bin/env python3
"""Offline contract checks for structured output and tool calling.

No network requests. Verifies each provider wire shape can carry the same
neutral schema / tool declaration / tool call, and that malformed provider
payloads are rejected with a typed error instead of crashing or lying.
Exit code is non-zero on any failure (no bare asserts: -O must not skip checks).
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import Any

NEUTRAL_SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "sources": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["answer", "sources"],
    "additionalProperties": False,
}

NEUTRAL_TOOL = {
    "name": "get_weather",
    "description": "Return current weather for a city.",
    "parameters": {
        "type": "object",
        "properties": {"city": {"type": "string"}},
        "required": ["city"],
        "additionalProperties": False,
    },
}

TOOL_ARGS = {"city": "London"}


class ContractError(Exception):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise ContractError(message)


def claude_payload() -> dict[str, Any]:
    return {
        "model": "claude-test",
        "max_tokens": 256,
        "system": "Return valid structured results.",
        "tools": [{"name": NEUTRAL_TOOL["name"], "description": NEUTRAL_TOOL["description"],
                   "input_schema": NEUTRAL_TOOL["parameters"]}],
        "messages": [{"role": "user", "content": "What is the weather?"}],
        "output_config": {"format": {"type": "json_schema", "schema": NEUTRAL_SCHEMA}},
    }


def gemini_payload() -> dict[str, Any]:
    return {
        "systemInstruction": {"parts": [{"text": "Return valid structured results."}]},
        "tools": [{"functionDeclarations": [{"name": NEUTRAL_TOOL["name"],
                                             "description": NEUTRAL_TOOL["description"],
                                             "parameters": NEUTRAL_TOOL["parameters"]}]}],
        "generationConfig": {"responseMimeType": "application/json", "responseSchema": NEUTRAL_SCHEMA},
        "contents": [{"role": "user", "parts": [{"text": "What is the weather?"}]}],
    }


def ollama_payload() -> dict[str, Any]:
    return {
        "model": "gemma4:e4b",
        "stream": False,
        "format": NEUTRAL_SCHEMA,
        "tools": [{"type": "function", "function": {"name": NEUTRAL_TOOL["name"],
                                                    "description": NEUTRAL_TOOL["description"],
                                                    "parameters": NEUTRAL_TOOL["parameters"]}}],
        "messages": [{"role": "user", "content": "What is the weather?"}],
    }


def openai_compatible_payload() -> dict[str, Any]:
    return {
        "model": "local-model",
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "agent_result", "schema": NEUTRAL_SCHEMA, "strict": True}},
        "tools": [{"type": "function", "function": {"name": NEUTRAL_TOOL["name"],
                                                    "description": NEUTRAL_TOOL["description"],
                                                    "parameters": NEUTRAL_TOOL["parameters"]}}],
        "messages": [{"role": "user", "content": "What is the weather?"}],
    }


def _require_dict(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ContractError(f"malformed {what}: expected object")
    return value


def _require_list(value: Any, what: str) -> list[Any]:
    if not isinstance(value, list) or not value:
        raise ContractError(f"malformed {what}: expected non-empty array")
    return value


def _tool_result(name: Any, args: Any) -> tuple[str, dict[str, Any]]:
    if not isinstance(name, str) or not name:
        raise ContractError("malformed tool call: missing name")
    if isinstance(args, str):
        try:
            args = json.loads(args or "{}")
        except json.JSONDecodeError as exc:
            raise ContractError("malformed tool call: arguments are not JSON") from exc
    if not isinstance(args, dict):
        raise ContractError("malformed tool call: arguments must be an object")
    return name, args


def parse_claude_tool_call(response: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    blocks = _require_list(_require_dict(response, "claude response").get("content"), "claude content")
    for block in blocks:
        if isinstance(block, dict) and block.get("type") == "tool_use":
            return _tool_result(block.get("name"), block.get("input"))
    raise ContractError("claude response has no tool_use block")


def parse_gemini_tool_call(response: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    candidates = _require_list(_require_dict(response, "gemini response").get("candidates"), "gemini candidates")
    parts = _require_list(_require_dict(_require_dict(candidates[0], "gemini candidate")
                                        .get("content"), "gemini content").get("parts"), "gemini parts")
    for part in parts:
        if isinstance(part, dict) and not part.get("thought") and isinstance(part.get("functionCall"), dict):
            call = part["functionCall"]
            return _tool_result(call.get("name"), call.get("args"))
    raise ContractError("gemini response has no functionCall part")


def parse_ollama_tool_call(response: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    message = _require_dict(_require_dict(response, "ollama response").get("message"), "ollama message")
    calls = _require_list(message.get("tool_calls"), "ollama tool_calls")
    fn = _require_dict(_require_dict(calls[0], "ollama tool call").get("function"), "ollama function")
    return _tool_result(fn.get("name"), fn.get("arguments"))


def parse_openai_tool_call(response: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    choices = _require_list(_require_dict(response, "openai response").get("choices"), "openai choices")
    message = _require_dict(_require_dict(choices[0], "openai choice").get("message"), "openai message")
    if message.get("refusal"):
        raise ContractError("openai response is a refusal, not a tool call")
    calls = _require_list(message.get("tool_calls"), "openai tool_calls")
    fn = _require_dict(_require_dict(calls[0], "openai tool call").get("function"), "openai function")
    return _tool_result(fn.get("name"), fn.get("arguments"))


def check_schema(payload: dict[str, Any], path: tuple[str, ...]) -> None:
    current: Any = payload
    for key in path:
        current = _require_dict(current, "payload").get(key)
    schema = _require_dict(current, "schema")
    check(schema.get("type") == "object", "schema type must be object")
    check(schema.get("required") == NEUTRAL_SCHEMA["required"], "schema required fields mismatch")


def run_case(name: str, builder: Callable[[], dict[str, Any]], schema_path: tuple[str, ...],
             parser: Callable[[dict[str, Any]], tuple[str, dict[str, Any]]],
             response: dict[str, Any], malformed: list[dict[str, Any]]) -> None:
    check_schema(builder(), schema_path)
    tool_name, args = parser(response)
    check(tool_name == NEUTRAL_TOOL["name"], f"{name}: tool name mismatch")
    check(args == TOOL_ARGS, f"{name}: tool args mismatch")
    for bad in malformed:
        try:
            parser(bad)
        except ContractError:
            continue
        raise ContractError(f"{name}: malformed payload was accepted: {bad!r}")
    print(f"PASS {name}: schema + tool round-trip, {len(malformed)} malformed cases rejected")


def main() -> int:
    try:
        run_case("claude", claude_payload, ("output_config", "format", "schema"), parse_claude_tool_call,
                 {"content": [{"type": "tool_use", "name": "get_weather", "input": TOOL_ARGS}]},
                 [{}, {"content": "nope"}, {"content": [{"type": "text", "text": "hi"}]},
                  {"content": [{"type": "tool_use", "input": TOOL_ARGS}]},
                  {"content": [{"type": "tool_use", "name": "get_weather", "input": "London"}]}])
        run_case("gemini", gemini_payload, ("generationConfig", "responseSchema"), parse_gemini_tool_call,
                 {"candidates": [{"content": {"parts": [{"functionCall": {"name": "get_weather", "args": TOOL_ARGS}}]}}]},
                 [{}, {"candidates": []}, {"candidates": [{"content": {"parts": [{"text": "hi"}]}}]},
                  {"candidates": [{"content": {"parts": [{"thought": True, "text": "thinking"}]}}]},
                  {"candidates": [{"content": {"parts": [{"functionCall": {"args": TOOL_ARGS}}]}}]}])
        run_case("ollama", ollama_payload, ("format",), parse_ollama_tool_call,
                 {"message": {"tool_calls": [{"function": {"name": "get_weather", "arguments": TOOL_ARGS}}]}},
                 [{}, {"message": {}}, {"message": {"tool_calls": []}},
                  {"message": {"tool_calls": [{"function": {"arguments": TOOL_ARGS}}]}},
                  {"message": {"tool_calls": [{"function": {"name": "get_weather", "arguments": 42}}]}}])
        run_case("openai_compatible", openai_compatible_payload,
                 ("response_format", "json_schema", "schema"), parse_openai_tool_call,
                 {"choices": [{"message": {"tool_calls": [
                     {"function": {"name": "get_weather", "arguments": json.dumps(TOOL_ARGS)}}]}}]},
                 [{}, {"choices": []}, {"choices": [{"message": {"refusal": "no"}}]},
                  {"choices": [{"message": {"tool_calls": [
                      {"function": {"name": "get_weather", "arguments": "not-json"}}]}}]},
                  {"choices": [{"message": {"tool_calls": [{"function": {"arguments": "{}"}}]}}]}])
        # Structured output must be parseable JSON, not prose.
        try:
            json.loads("the answer is London")
        except json.JSONDecodeError:
            print("PASS structured: non-JSON output is detectable")
        else:
            raise ContractError("structured: non-JSON output was accepted")
    except ContractError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    print("PASS provider matrix: 4 providers verified; no network requests made")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
