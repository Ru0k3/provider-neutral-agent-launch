"""Provider-switch drill: neutrality proven in code, not just claimed.

One fixed call -- same user input, same system prompt, same ``echo`` tool,
same structured-output schema -- is run through every route the reference
service supports, changing *only* environment variables between runs in a
single process. A fake transport returns the equivalent reply in each
provider's wire shape (round 1: an ``echo`` tool call; round 2: the final
structured JSON), so any difference in the resulting ``AgentResult`` is a
contract difference in the adapter, not a difference in the model.

Routes: ``mock``, ``gemini``, ``claude``, ``ollama``, ``openai`` and
``openai_compatible``. There is no bare ``openai`` provider in the code:
OpenAI is reached as ``openai_compatible`` + ``BASE_URL=https://api.openai.com/v1``
(pinned by ``test_bare_openai_provider_name_is_not_a_route`` below), which
also means its ``AgentResult.provider`` is indistinguishable from any other
OpenAI-compatible vendor -- only ``model`` differs.

Known contract differences this drill pins rather than hides:

- ``finish_reason`` is normalized to one neutral vocabulary (``stop``)
  even though gemini says ``STOP`` and claude says ``end_turn`` on the wire.
- ``AgentResult`` has no ``status`` field. The neutral status surfaces are
  the tool-event ``status`` (``ok`` on every route) and the HTTP status of
  ``POST /run`` (200 on every route, same response keys -- and that response
  carries no provider/model/finish_reason at all).
- ``trace_id`` differs per run by design; only its shape is asserted.
- Usage *values* match here only because the equivalent replies were
  engineered to sum to the mock's counts. The real contract is the usage
  *keys* (``input_tokens``/``output_tokens``); providers may add optional
  cache/reasoning keys the mock never emits.
- Vendor-named key variables (``OPENAI_API_KEY``, ``GROQ_API_KEY``, ...)
  are not read. Every OpenAI-compatible vendor's key must be renamed to
  ``OPENAI_COMPATIBLE_API_KEY`` when switching.

No live calls: transport is faked at ``app.urlopen`` and raises if a route
makes a call it should not (mock) or one call too many. Environment and
the tool registry are snapshotted before the drill and asserted restored
after it.
"""

import json
import os
from dataclasses import fields

import pytest
from conftest import FakeResponse

USER_INPUT = "ping pong"
SYSTEM = "Be concise."
SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}, "count": {"type": "integer"}},
    "required": ["answer", "count"],
    "additionalProperties": False,
}
# What mock builds for this call: echo("ping pong") -> "ping pong", seed text
# "Mock tool echo result: ping pong" fills the string property, integer -> 0.
EXPECTED_STRUCTURED = {"answer": "Mock tool echo result: ping pong", "count": 0}
EXPECTED_OUTPUT = json.dumps(EXPECTED_STRUCTURED)
EXPECTED_TOOL_EVENTS = [{"name": "echo", "args": {"text": USER_INPUT}, "status": "ok", "result": USER_INPUT}]
# Mock usage is word counts: input 2 words, output JSON 9 words. Each fake
# provider reply below splits its usage across the two rounds to sum to the
# same totals, so equality here is stronger than the keys-only contract.
EXPECTED_USAGE = {"input_tokens": 2, "output_tokens": 9}
EXPECTED_CORE = {
    "output": EXPECTED_OUTPUT,
    "structured_output": EXPECTED_STRUCTURED,
    "tool_events": EXPECTED_TOOL_EVENTS,
    "usage": EXPECTED_USAGE,
    "warnings": [],
}

# Every env var that could steer a run. The drill deletes all of them before
# applying a route's env, so a value left over from the previous route (or
# the developer shell -- conftest does not clear *_MODEL / OLLAMA_API_KEY)
# can never leak into the next provider.
ROUTE_ENV_VARS = [
    "PROVIDER",
    "MODEL",
    "BASE_URL",
    "MAX_TOKENS",
    "MAX_TOOL_ROUNDS",
    "MAX_OUTPUT_CHARS",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GEMINI_MODEL",
    "ANTHROPIC_API_KEY",
    "CLAUDE_API_KEY",
    "CLAUDE_MODEL",
    "OLLAMA_API_KEY",
    "OLLAMA_MODEL",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_MODEL",
    "OPENAI_COMPATIBLE_API_KEY",
    "OPENAI_COMPATIBLE_MODEL",
]

# Round usage splits: (input, output) per round, summing to EXPECTED_USAGE.
_ROUND_USAGE = [(1, 4), (1, 5)]


def _tool_reply(kind):
    """Round 1 in each wire shape: call echo with the same arguments."""
    inp, out = _ROUND_USAGE[0]
    if kind == "gemini":
        return {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {
                        "parts": [{"functionCall": {"id": "call-1", "name": "echo", "args": {"text": USER_INPUT}}}]
                    },
                }
            ],
            "usageMetadata": {"promptTokenCount": inp, "candidatesTokenCount": out},
        }
    if kind == "claude":
        return {
            "stop_reason": "tool_use",
            "content": [{"type": "tool_use", "id": "call-1", "name": "echo", "input": {"text": USER_INPUT}}],
            "usage": {"input_tokens": inp, "output_tokens": out},
        }
    if kind == "ollama":
        return {
            "message": {
                "content": "",
                "tool_calls": [{"id": "call-1", "function": {"name": "echo", "arguments": {"text": USER_INPUT}}}],
            },
            "done_reason": "stop",
            "prompt_eval_count": inp,
            "eval_count": out,
        }
    # openai_compatible wire shape (also the "openai" route and every vendor).
    return {
        "choices": [
            {
                "finish_reason": "tool_calls",
                "message": {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call-1",
                            "type": "function",
                            "function": {"name": "echo", "arguments": json.dumps({"text": USER_INPUT})},
                        }
                    ],
                },
            }
        ],
        "usage": {"prompt_tokens": inp, "completion_tokens": out},
    }


def _final_reply(kind):
    """Round 2 in each wire shape: the same final structured JSON text."""
    inp, out = _ROUND_USAGE[1]
    if kind == "gemini":
        return {
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": EXPECTED_OUTPUT}]}}],
            "usageMetadata": {"promptTokenCount": inp, "candidatesTokenCount": out},
        }
    if kind == "claude":
        return {
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": EXPECTED_OUTPUT}],
            "usage": {"input_tokens": inp, "output_tokens": out},
        }
    if kind == "ollama":
        return {
            "message": {"content": EXPECTED_OUTPUT},
            "done_reason": "stop",
            "prompt_eval_count": inp,
            "eval_count": out,
        }
    return {
        "choices": [{"finish_reason": "stop", "message": {"content": EXPECTED_OUTPUT}}],
        "usage": {"prompt_tokens": inp, "completion_tokens": out},
    }


# Route order matters: a BASE_URL route (openai) is followed by routes with
# no BASE_URL (gemini, claude), so env leakage between switches would show.
ROUTES = [
    {  # MODEL is set but mock ignores it: provider and model stay "mock".
        "label": "mock",
        "kind": None,
        "env": {"PROVIDER": "mock", "MODEL": "mock-route-model"},
        "provider": "mock",
        "model": "mock",
        "finish_reason": "stop",
        "url": None,
        "auth": None,
    },
    {  # The "openai" route: openai_compatible pointed at api.openai.com.
        "label": "openai",
        "kind": "openai_compatible",
        "env": {
            "PROVIDER": "openai_compatible",
            "MODEL": "openai-switch-test",
            "BASE_URL": "https://api.openai.com/v1",
            "OPENAI_COMPATIBLE_API_KEY": "fake-openai-key",
        },
        "provider": "openai_compatible",
        "model": "openai-switch-test",
        "finish_reason": "stop",
        "url": "https://api.openai.com/v1/chat/completions",
        "auth": ("Authorization", "Bearer fake-openai-key"),
    },
    {
        "label": "gemini",
        "kind": "gemini",
        "env": {"PROVIDER": "gemini", "MODEL": "gemini-switch-test", "GEMINI_API_KEY": "fake-gemini-key"},
        "provider": "gemini",
        "model": "gemini-switch-test",
        "finish_reason": "stop",  # normalized from provider-raw STOP
        "url": ("https://generativelanguage.googleapis.com/v1beta/models/gemini-switch-test:generateContent"),
        "auth": ("X-goog-api-key", "fake-gemini-key"),
    },
    {
        "label": "claude",
        "kind": "claude",
        "env": {"PROVIDER": "claude", "MODEL": "claude-switch-test", "ANTHROPIC_API_KEY": "fake-claude-key"},
        "provider": "claude",
        "model": "claude-switch-test",
        "finish_reason": "stop",  # normalized from provider-raw end_turn
        "url": "https://api.anthropic.com/v1/messages",
        "auth": ("X-api-key", "fake-claude-key"),
    },
    {
        "label": "ollama",
        "kind": "ollama",
        "env": {
            "PROVIDER": "ollama",
            "MODEL": "ollama-switch-test",
            "BASE_URL": "http://localhost:11434/api",
            "OLLAMA_API_KEY": "fake-ollama-key",
        },
        "provider": "ollama",
        "model": "ollama-switch-test",
        "finish_reason": "stop",
        "url": "http://localhost:11434/api/chat",
        "auth": ("Authorization", "Bearer fake-ollama-key"),
    },
    {
        "label": "openai_compatible",
        "kind": "openai_compatible",
        "env": {
            "PROVIDER": "openai_compatible",
            "MODEL": "compat-switch-test",
            "BASE_URL": "https://llm.example/v1",
            "OPENAI_COMPATIBLE_API_KEY": "fake-compat-key",
        },
        "provider": "openai_compatible",
        "model": "compat-switch-test",
        "finish_reason": "stop",
        "url": "https://llm.example/v1/chat/completions",
        "auth": ("Authorization", "Bearer fake-compat-key"),
    },
]


class FakeTransport:
    """Queued fake urlopen: records requests, refuses unexpected calls."""

    def __init__(self, payloads):
        self._payloads = list(payloads)
        self.requests = []

    def __call__(self, request, timeout=None, **kwargs):
        self.requests.append(request)
        if not self._payloads:
            raise AssertionError(f"unexpected transport call to {request.full_url}")
        return FakeResponse(self._payloads.pop(0))


def _apply_route_env(monkeypatch, env):
    for name in ROUTE_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    # Exactly the route's vars are set: nothing leaked from the last switch.
    assert {n for n in ROUTE_ENV_VARS if n in os.environ} == set(env)


def _snapshot(app_mod):
    return dict(os.environ), dict(app_mod.TOOLS), app_mod._approval_callback, app_mod.urlopen


def _assert_restored(app_mod, snapshot):
    env, tools, approval, urlopen = snapshot
    assert dict(os.environ) == env
    assert app_mod.TOOLS == tools  # same registry, same Tool objects
    assert app_mod._approval_callback is approval
    assert app_mod.urlopen is urlopen


def _run_all_routes(app_mod, monkeypatch):
    """The drill itself. Returns {label: (result, transport)}.

    The call site never changes -- no provider argument anywhere. Only the
    environment (and the test's fake transport) changes between routes.
    """
    snapshot = _snapshot(app_mod)
    results = {}
    with monkeypatch.context() as mp:
        for route in ROUTES:
            _apply_route_env(mp, route["env"])
            kind = route["kind"]
            transport = FakeTransport([] if kind is None else [_tool_reply(kind), _final_reply(kind)])
            mp.setattr(app_mod, "urlopen", transport)
            result = app_mod.run_agent(USER_INPUT, SYSTEM, output_schema=SCHEMA, tools=["echo"])
            results[route["label"]] = (result, transport)
    _assert_restored(app_mod, snapshot)
    return results


def _core(result):
    return {name: getattr(result, name) for name in EXPECTED_CORE}


def _assert_wire(route, transport):
    """Same input/tool/schema reached the provider; auth in header, not URL."""
    if route["kind"] is None:
        assert transport.requests == [], "mock must not touch the transport"
        return
    assert len(transport.requests) == 2  # tool round + final round
    for request in transport.requests:
        assert request.full_url == route["url"], route["label"]
        header, value = route["auth"]
        assert request.get_header(header) == value, route["label"]
        assert value.removeprefix("Bearer ") not in request.full_url
        body = json.loads(request.data)
        dumped = json.dumps(body)
        assert USER_INPUT in dumped and SYSTEM in dumped, route["label"]
        assert '"echo"' in dumped, route["label"]  # tool declaration sent
        # The same schema, translated into each provider's own slot.
        kind = route["kind"]
        if kind == "gemini":
            assert body["generationConfig"]["responseSchema"] == SCHEMA
        elif kind == "claude":
            assert body["output_config"]["format"]["schema"] == SCHEMA
        elif kind == "ollama":
            assert body["format"] == SCHEMA
        else:
            assert body["response_format"]["json_schema"]["schema"] == SCHEMA


def test_switch_drill_same_contract_every_provider(app_mod, monkeypatch):
    results = _run_all_routes(app_mod, monkeypatch)
    assert [route["label"] for route in ROUTES] == ["mock", "openai", "gemini", "claude", "ollama", "openai_compatible"]

    trace_ids = set()
    for route in ROUTES:
        result, transport = results[route["label"]]
        # Identical contract core on every route: output, structured output,
        # tool events (incl. status "ok"), usage keys *and* values, warnings.
        assert _core(result) == EXPECTED_CORE, route["label"]
        assert set(result.usage) == {"input_tokens", "output_tokens"}
        # Only provider/model are allowed to differ -- and they are exactly
        # what the env said (mock and the openai route: see module docstring).
        assert result.provider == route["provider"], route["label"]
        assert result.model == route["model"], route["label"]
        # finish_reason is normalized to one neutral vocabulary.
        assert result.finish_reason == route["finish_reason"], route["label"]
        # AgentResult shape is pinned: there is no neutral "status" field.
        assert {f.name for f in fields(result)} == {
            "output",
            "provider",
            "model",
            "usage",
            "tool_events",
            "warnings",
            "finish_reason",
            "structured_output",
            "trace_id",
        }
        assert not hasattr(result, "status")
        assert len(result.trace_id) == 32
        int(result.trace_id, 16)  # hex
        trace_ids.add(result.trace_id)
        _assert_wire(route, transport)

    # Every route agrees with every other route, not just with the fixture.
    cores = [_core(results[route["label"]][0]) for route in ROUTES]
    assert all(core == cores[0] for core in cores)
    assert len(trace_ids) == len(ROUTES)  # unique per run, by design
    # The openai route is indistinguishable from a generic compatible vendor
    # in the result itself: same provider string, only the model differs.
    assert results["openai"][0].provider == results["openai_compatible"][0].provider == "openai_compatible"


def test_finish_reason_is_neutral_across_switch(app_mod, monkeypatch):
    results = _run_all_routes(app_mod, monkeypatch)
    assert {result.finish_reason for result, _ in results.values()} == {"stop"}


def test_bare_openai_provider_name_is_not_a_route(app_mod, monkeypatch):
    # Switching to OpenAI by name alone fails before any transport, even
    # with the vendor-named variables an operator would naturally set:
    # OPENAI_API_KEY / OPENAI_BASE_URL are never read by the service.
    snapshot = _snapshot(app_mod)
    with monkeypatch.context() as mp:
        _apply_route_env(
            mp,
            {
                "PROVIDER": "openai",
                "MODEL": "openai-switch-test",
                "OPENAI_API_KEY": "fake-openai-key",
                "OPENAI_BASE_URL": "https://api.openai.com/v1",
            },
        )
        transport = FakeTransport([])
        mp.setattr(app_mod, "urlopen", transport)
        with pytest.raises(ValueError, match="Unsupported PROVIDER: openai"):
            app_mod.run_agent(USER_INPUT, SYSTEM, output_schema=SCHEMA, tools=["echo"])
        assert transport.requests == []
    _assert_restored(app_mod, snapshot)


# OpenAI-compatible vendors differ only by BASE_URL (+ key + model). Style
# URLs per vendor docs; transport is fake, so nothing here is a live call.
VENDORS = [
    ("openai", "https://api.openai.com/v1"),
    ("groq", "https://api.groq.com/openai/v1"),
    ("together", "https://api.together.xyz/v1"),
    ("fireworks", "https://api.fireworks.ai/inference/v1"),
    # Trailing slash on purpose: must not become "//chat/completions".
    ("openrouter", "https://openrouter.ai/api/v1/"),
]


def test_openai_compatible_base_url_mapping_per_vendor(app_mod, monkeypatch):
    snapshot = _snapshot(app_mod)
    with monkeypatch.context() as mp:
        for vendor, base_url in VENDORS:
            key = f"fake-{vendor}-key"
            model = f"{vendor}-switch-test"
            # Same provider name every time; only BASE_URL/key/model switch.
            # The key must live in OPENAI_COMPATIBLE_API_KEY -- a vendor-named
            # variable such as GROQ_API_KEY would simply never be read.
            _apply_route_env(
                mp,
                {
                    "PROVIDER": "openai_compatible",
                    "MODEL": model,
                    "BASE_URL": base_url,
                    "OPENAI_COMPATIBLE_API_KEY": key,
                },
            )
            transport = FakeTransport([_tool_reply("openai_compatible"), _final_reply("openai_compatible")])
            mp.setattr(app_mod, "urlopen", transport)
            result = app_mod.run_agent(USER_INPUT, SYSTEM, output_schema=SCHEMA, tools=["echo"])

            # Result contract is vendor-neutral; only the model names it.
            assert _core(result) == EXPECTED_CORE, vendor
            assert result.provider == "openai_compatible", vendor
            assert result.model == model, vendor
            assert result.finish_reason == "stop", vendor
            # Wire: exact destination and Bearer auth, key never in the URL.
            expected_url = base_url.rstrip("/") + "/chat/completions"
            assert len(transport.requests) == 2, vendor
            for request in transport.requests:
                assert request.full_url == expected_url, vendor
                assert request.get_header("Authorization") == f"Bearer {key}", vendor
                assert key not in request.full_url, vendor
                body = json.loads(request.data)
                assert body["model"] == model, vendor
                assert body["response_format"]["json_schema"]["schema"] == SCHEMA
    _assert_restored(app_mod, snapshot)


def test_switch_drill_http_status_and_response_keys(app_mod, client, monkeypatch, configure_auth):
    # The other neutral "status": POST /run answers 200 with the same keys
    # and the same core payload on every route. Note the response carries
    # no provider/model/finish_reason/status field at all.
    keys = configure_auth()
    payload = {"input": USER_INPUT, "system": SYSTEM, "output_schema": SCHEMA, "tools": ["echo"]}
    snapshot = _snapshot(app_mod)
    bodies = {}
    with monkeypatch.context() as mp:
        for route in ROUTES:
            _apply_route_env(mp, route["env"])
            kind = route["kind"]
            transport = FakeTransport([] if kind is None else [_tool_reply(kind), _final_reply(kind)])
            mp.setattr(app_mod, "urlopen", transport)
            response = client.post("/run", json=payload, headers={"X-API-Key": keys["tenant-a"]})
            assert response.status_code == 200, route["label"]
            bodies[route["label"]] = response.json()
            _assert_wire(route, transport)
    _assert_restored(app_mod, snapshot)

    expected_keys = {
        "output",
        "conversation_id",
        "tenant_id",
        "usage",
        "tool_events",
        "warnings",
        "trace_id",
        "structured_output",
    }
    trace_ids = set()
    for route in ROUTES:
        body = bodies[route["label"]]
        assert set(body) == expected_keys, route["label"]
        assert {name: body[name] for name in EXPECTED_CORE} == EXPECTED_CORE
        assert body["conversation_id"] == "" and body["tenant_id"] == "tenant-a"
        trace_ids.add(body["trace_id"])
    assert len(trace_ids) == len(ROUTES)
