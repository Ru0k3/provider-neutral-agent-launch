"""Tool registry, approval gate, usage cleaning, and the HTTP layer.

Transport is faked at ``app.urlopen``; no test here touches the network.
The tool registry and the approval callback are process-global, so the
autouse fixture below snapshots both (plus the two env knobs conftest does
not clear) and restores them exactly after every test, including tests
that overwrite or unregister the built-in tools.
"""

import json
from email.message import Message
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pytest
from conftest import FakeResponse

URL = "https://provider.example/v1/chat"


@pytest.fixture(autouse=True)
def restore_tool_globals(app_mod, monkeypatch):
    saved_tools = dict(app_mod.TOOLS)
    saved_callback = app_mod._approval_callback
    monkeypatch.delenv("TOTAL_DEADLINE_SECONDS", raising=False)
    monkeypatch.delenv("MAX_RESPONSE_BYTES", raising=False)
    yield
    app_mod.TOOLS.clear()
    app_mod.TOOLS.update(saved_tools)
    app_mod.set_approval_callback(saved_callback)


def register(app_mod, name="cov_tool", handler=None, **kwargs):
    return app_mod.register_tool(name, {"type": "object", "properties": {}}, handler or (lambda args: "done"), **kwargs)


class SizedResponse:
    """urlopen response whose read() honours the size argument, like a socket."""

    def __init__(self, payload):
        self.payload = payload
        self.read_sizes = []
        self.entered = False
        self.closed = False

    def read(self, size=-1):
        self.read_sizes.append(size)
        if size is None or size < 0:
            return self.payload
        return self.payload[:size]

    def __enter__(self):
        self.entered = True
        return self

    def __exit__(self, exc_type, exc, tb):
        self.closed = True
        return False


def http_error(code, retry_after=None):
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return HTTPError(URL, code, f"HTTP {code}", headers, None)


def install_urlopen(app_mod, monkeypatch, outcomes):
    """Fake urlopen replaying outcomes (exceptions raise, values return)."""
    calls = []
    queue = list(outcomes)

    def _urlopen(request, timeout=None, **kwargs):
        calls.append((request, timeout))
        if not queue:
            raise AssertionError("urlopen called more times than expected")
        outcome = queue.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(app_mod, "urlopen", _urlopen)
    return calls


def install_fake_time(app_mod, monkeypatch, monotonic):
    """Replace app.time so deadline/retry tests are deterministic and fast."""
    sleeps = []
    if not callable(monotonic):
        value = monotonic
        monotonic = lambda: value  # noqa: E731
    monkeypatch.setattr(app_mod, "time", SimpleNamespace(monotonic=monotonic, sleep=sleeps.append))
    return sleeps


def bare_request():
    return Request(URL, data=b"{}", headers={"Content-Type": "application/json"}, method="POST")


# ---------------------------------------------------------------- registry
def test_register_tool_stores_fields_and_defaults_description_to_name(app_mod):
    schema = {"type": "object", "properties": {"x": {"type": "string"}}}
    handler = lambda args: "ok"  # noqa: E731
    tool = app_mod.register_tool("cov_plain", schema, handler)
    assert app_mod.TOOLS["cov_plain"] is tool
    assert tool.name == "cov_plain"
    assert tool.schema is schema
    assert tool.handler is handler
    assert tool.side_effecting is False
    assert tool.description == "cov_plain"


def test_register_tool_keeps_explicit_description_and_side_effect_flag(app_mod):
    tool = register(app_mod, "cov_wipe", side_effecting=True, description="Wipe it")
    assert tool.side_effecting is True
    assert tool.description == "Wipe it"


@pytest.mark.parametrize("name", ["a", "A-1_2", "x" * 64, "-", "_", "tool-9_final"])
def test_register_tool_accepts_valid_names(app_mod, name):
    assert register(app_mod, name).name == name
    assert name in app_mod.TOOLS


@pytest.mark.parametrize("name", ["", "x" * 65, "has space", "dot.name", "slash/name", "colon:name", "tööl"])
def test_register_tool_rejects_invalid_names(app_mod, name):
    with pytest.raises(ValueError, match="invalid tool registration"):
        register(app_mod, name)
    assert name not in app_mod.TOOLS


@pytest.mark.parametrize("name", [None, 123, b"echo"])
def test_register_tool_rejects_non_string_names_with_type_error(app_mod, name):
    with pytest.raises(TypeError):
        register(app_mod, name)


@pytest.mark.parametrize("handler", [None, "handler", 42])
def test_register_tool_rejects_non_callable_handler(app_mod, handler):
    with pytest.raises(ValueError, match="invalid tool registration"):
        app_mod.register_tool("cov_bad_handler", {}, handler)
    assert "cov_bad_handler" not in app_mod.TOOLS


@pytest.mark.parametrize("schema", [None, [], "schema", 42])
def test_register_tool_rejects_non_dict_schema(app_mod, schema):
    with pytest.raises(ValueError, match="invalid tool registration"):
        app_mod.register_tool("cov_bad_schema", schema, lambda args: "ok")
    assert "cov_bad_schema" not in app_mod.TOOLS


def test_register_tool_overwrites_existing_entry(app_mod):
    first = register(app_mod, "cov_dup", handler=lambda args: "first")
    second = register(app_mod, "cov_dup", handler=lambda args: "second")
    assert app_mod.TOOLS["cov_dup"] is second
    assert app_mod.TOOLS["cov_dup"] is not first
    text, _ = app_mod._execute_tool("cov_dup", {}, None)
    assert text == "second"


def test_register_tool_can_overwrite_builtin_but_fixture_restores_it(app_mod):
    register(app_mod, "echo", handler=lambda args: "replaced")
    text, _ = app_mod._execute_tool("echo", {"text": "hi"}, None)
    assert text == "replaced"


def test_builtin_registry_and_callback_are_intact(app_mod):
    # Guards the fixture restore: runs after tests that replaced/unregistered
    # built-ins and installed approval callbacks.
    assert app_mod.TOOLS["echo"].description == "Echo text back"
    assert app_mod.TOOLS["demo_delete"].side_effecting is True
    assert app_mod._approval_callback is None
    text, event = app_mod._execute_tool("echo", {"text": "hi"}, None)
    assert (text, event["status"]) == ("hi", "ok")


def test_unregister_tool_removes_existing_and_ignores_missing(app_mod):
    register(app_mod, "cov_gone")
    app_mod.unregister_tool("cov_gone")
    assert "cov_gone" not in app_mod.TOOLS
    app_mod.unregister_tool("cov_gone")  # second time: no error
    app_mod.unregister_tool("never-registered")


def test_unregister_builtin_tool(app_mod):
    app_mod.unregister_tool("get_time")
    assert "get_time" not in app_mod.TOOLS
    text, event = app_mod._execute_tool("get_time", {}, None)
    assert text == "unknown tool"
    assert event["status"] == "error"


def test_set_approval_callback_sets_and_clears(app_mod):
    callback = lambda name, args: True  # noqa: E731
    app_mod.set_approval_callback(callback)
    assert app_mod._approval_callback is callback
    app_mod.set_approval_callback(None)
    assert app_mod._approval_callback is None


# ---------------------------------------------------------------- execution
def test_execute_tool_string_result_and_event(app_mod):
    register(app_mod, "cov_echo_args", handler=lambda args: f"got {args['x']}")
    text, event = app_mod._execute_tool("cov_echo_args", {"x": 1}, None)
    assert text == "got 1"
    assert event == {"name": "cov_echo_args", "args": {"x": 1}, "status": "ok", "result": "got 1"}


@pytest.mark.parametrize(
    "result,expected",
    [
        ({"a": 1}, '{"a": 1}'),
        ([1, "two"], '[1, "two"]'),
        (42, "42"),
        (None, "null"),
        (True, "true"),
    ],
)
def test_execute_tool_json_encodes_non_string_results(app_mod, result, expected):
    register(app_mod, "cov_json_result", handler=lambda args: result)
    text, event = app_mod._execute_tool("cov_json_result", {}, None)
    assert text == expected
    assert event["status"] == "ok"
    assert event["result"] == expected


def test_execute_tool_truncates_long_results(app_mod):
    register(app_mod, "cov_long", handler=lambda args: "y" * 9000)
    text, event = app_mod._execute_tool("cov_long", {}, None)
    assert text == "y" * 8000
    assert event["result"] == "y" * 8000


def test_execute_unknown_tool(app_mod):
    text, event = app_mod._execute_tool("cov_missing", {"x": 1}, None)
    assert text == "unknown tool"
    assert event == {"name": "cov_missing", "args": {"x": 1}, "status": "error", "result": "unknown tool"}


@pytest.mark.parametrize("bad_args", [None, [], "text", 42, True])
def test_execute_tool_coerces_non_dict_args_to_empty(app_mod, bad_args):
    seen = []
    register(app_mod, "cov_args", handler=lambda args: seen.append(args) or "ok")
    text, event = app_mod._execute_tool("cov_args", bad_args, None)
    assert text == "ok"
    assert seen == [{}]
    assert event["args"] == {}


def test_execute_unknown_tool_with_non_dict_args(app_mod):
    text, event = app_mod._execute_tool("cov_missing", "junk", None)
    assert text == "unknown tool"
    assert event["args"] == {}
    assert event["status"] == "error"


def test_execute_tool_handler_exception_is_generic_and_leaks_nothing(app_mod):
    secret = "handler-secret-detail"

    def boom(args):
        raise RuntimeError(secret)

    register(app_mod, "cov_boom", handler=boom)
    text, event = app_mod._execute_tool("cov_boom", {}, None)
    assert text == "tool error"
    assert event["status"] == "error"
    assert event["result"] == "tool error"
    assert secret not in text
    assert secret not in json.dumps(event)


def test_execute_tool_handler_missing_required_arg_is_tool_error(app_mod):
    register(app_mod, "cov_needs", handler=lambda args: args["required"])
    text, event = app_mod._execute_tool("cov_needs", {}, None)
    assert text == "tool error"
    assert event["status"] == "error"


@pytest.mark.parametrize(
    "bad_args",
    [
        {},  # missing required "x"
        {"x": 123},  # wrong type for "x"
        {"x": "ok", "extra": 1},  # additionalProperties is False
    ],
)
def test_execute_tool_schema_invalid_args_never_reach_handler(app_mod, bad_args):
    # references/structured-output-and-tools.md: validate arguments against
    # the neutral schema before executing; schema-invalid arguments are a
    # tool error returned to the model, and the handler must not run.
    calls = []
    schema = {
        "type": "object",
        "properties": {"x": {"type": "string"}},
        "required": ["x"],
        "additionalProperties": False,
    }
    app_mod.register_tool("cov_schema_checked", schema, lambda args: calls.append(args) or "ran")
    text, event = app_mod._execute_tool("cov_schema_checked", bad_args, None)
    assert text == "invalid tool arguments"
    assert event["status"] == "error"
    assert calls == []


@pytest.mark.parametrize("result", [object(), b"bytes", {"a", "b"}])
def test_execute_tool_non_serializable_result_is_tool_error(app_mod, result):
    register(app_mod, "cov_unserializable", handler=lambda args: result)
    text, event = app_mod._execute_tool("cov_unserializable", {}, None)
    assert text == "tool error"
    assert event["status"] == "error"


def test_side_effecting_tool_denied_without_any_approval(app_mod):
    calls = []
    register(app_mod, "cov_delete", handler=lambda args: calls.append(args) or "deleted", side_effecting=True)
    text, event = app_mod._execute_tool("cov_delete", {"target": "x"}, None)
    assert text == "denied: approval required"
    assert event["status"] == "denied"
    assert event["result"] == "approval required"
    assert calls == []


def test_side_effecting_tool_approved_by_name_skips_callback(app_mod):
    callback_calls = []
    app_mod.set_approval_callback(lambda name, args: callback_calls.append(name) or False)
    register(app_mod, "cov_delete", handler=lambda args: "deleted", side_effecting=True)
    text, event = app_mod._execute_tool("cov_delete", {"target": "x"}, {"cov_delete"})
    assert text == "deleted"
    assert event["status"] == "ok"
    assert callback_calls == []


@pytest.mark.parametrize("approved", [None, set(), {"some_other_tool"}])
def test_side_effecting_tool_approved_by_callback(app_mod, approved):
    seen = []
    app_mod.set_approval_callback(lambda name, args: seen.append((name, args)) or True)
    register(app_mod, "cov_delete", handler=lambda args: f"deleted {args['target']}", side_effecting=True)
    text, event = app_mod._execute_tool("cov_delete", {"target": "x"}, approved)
    assert text == "deleted x"
    assert event["status"] == "ok"
    assert seen == [("cov_delete", {"target": "x"})]


@pytest.mark.parametrize("verdict", [False, 0, "", None])
def test_side_effecting_tool_denied_by_callback(app_mod, verdict):
    calls = []
    app_mod.set_approval_callback(lambda name, args: verdict)
    register(app_mod, "cov_delete", handler=lambda args: calls.append(args) or "deleted", side_effecting=True)
    text, event = app_mod._execute_tool("cov_delete", {}, set())
    assert text == "denied: approval required"
    assert event["status"] == "denied"
    assert calls == []


@pytest.mark.parametrize("verdict", [True, 1, "yes"])
def test_side_effecting_tool_truthy_callback_verdict_approves(app_mod, verdict):
    app_mod.set_approval_callback(lambda name, args: verdict)
    register(app_mod, "cov_delete", handler=lambda args: "deleted", side_effecting=True)
    text, event = app_mod._execute_tool("cov_delete", {}, None)
    assert text == "deleted"
    assert event["status"] == "ok"


def test_approval_callback_exception_denies_and_leaks_nothing(app_mod):
    secret = "approver-secret-detail"

    def broken(name, args):
        raise RuntimeError(secret)

    app_mod.set_approval_callback(broken)
    register(app_mod, "cov_delete", handler=lambda args: "deleted", side_effecting=True)
    text, event = app_mod._execute_tool("cov_delete", {}, None)
    assert text == "denied: approval required"
    assert event["status"] == "denied"
    assert secret not in json.dumps(event)


def test_non_callable_approval_callback_denies(app_mod):
    app_mod.set_approval_callback("not-a-callable")  # type: ignore[arg-type]
    register(app_mod, "cov_delete", handler=lambda args: "deleted", side_effecting=True)
    text, event = app_mod._execute_tool("cov_delete", {}, None)
    assert text == "denied: approval required"
    assert event["status"] == "denied"


def test_non_side_effecting_tool_never_consults_callback(app_mod):
    def broken(name, args):
        raise AssertionError("callback must not be consulted")

    app_mod.set_approval_callback(broken)
    register(app_mod, "cov_read", handler=lambda args: "read")
    text, event = app_mod._execute_tool("cov_read", {}, None)
    assert text == "read"
    assert event["status"] == "ok"


def test_builtin_demo_delete_denied_then_approved(app_mod):
    text, event = app_mod._execute_tool("demo_delete", {"target": "thing"}, None)
    assert text == "denied: approval required"
    assert event["status"] == "denied"
    text, event = app_mod._execute_tool("demo_delete", {"target": "thing"}, {"demo_delete"})
    assert text == "deleted thing"
    assert event["status"] == "ok"


# ---------------------------------------------------------------- selection
@pytest.mark.parametrize("names", [None, []])
def test_selected_tools_empty_selection(app_mod, names):
    assert app_mod._selected_tools(names) == []


def test_selected_tools_preserves_order_and_duplicates(app_mod):
    tools = app_mod._selected_tools(["demo_delete", "echo", "echo"])
    assert [tool.name for tool in tools] == ["demo_delete", "echo", "echo"]
    assert tools[1] is app_mod.TOOLS["echo"]


def test_selected_tools_unknown_name_raises(app_mod):
    with pytest.raises(ValueError, match="unknown tool: cov_missing"):
        app_mod._selected_tools(["cov_missing"])


def test_selected_tools_unknown_after_valid_raises(app_mod):
    with pytest.raises(ValueError, match="unknown tool: cov_missing"):
        app_mod._selected_tools(["echo", "cov_missing"])


# ---------------------------------------------------------------- usage
def test_clean_usage_renames_and_ignores_unmapped_keys(app_mod):
    raw = {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14}
    mapping = {"prompt_tokens": "input_tokens", "completion_tokens": "output_tokens"}
    assert app_mod._clean_usage(raw, mapping) == {"input_tokens": 10, "output_tokens": 4}


@pytest.mark.parametrize("raw", [None, [], "usage", 42, True])
def test_clean_usage_non_dict_raw_is_empty(app_mod, raw):
    assert app_mod._clean_usage(raw, {"a": "a"}) == {}


def test_clean_usage_empty_mapping_is_empty(app_mod):
    assert app_mod._clean_usage({"a": 5}, {}) == {}


def test_clean_usage_drops_junk_and_keeps_bounds(app_mod):
    raw = {
        "bool_true": True,
        "bool_false": False,
        "float_int": 3.0,
        "float_frac": 3.5,
        "float_negative": -3.0,
        "negative": -1,
        "over_cap": 100_000_001,
        "float_over_cap": 200_000_000.0,
        "string": "5",
        "none": None,
        "list": [5],
        "zero": 0,
        "at_cap": 100_000_000,
        # "missing" is in the mapping but absent from raw.
    }
    mapping = {key: key for key in [*raw, "missing"]}
    assert app_mod._clean_usage(raw, mapping) == {"float_int": 3, "zero": 0, "at_cap": 100_000_000}


class FakeTokens:
    def __init__(self):
        self.recorded = []

    def labels(self, provider, direction):
        recorded = self.recorded
        return SimpleNamespace(inc=lambda value: recorded.append((provider, direction, value)))


@pytest.fixture
def fake_tokens(app_mod, monkeypatch):
    tokens = FakeTokens()
    monkeypatch.setattr(app_mod, "TOKENS", tokens)
    return tokens


def test_record_usage_records_each_direction(app_mod, fake_tokens):
    app_mod._record_usage("claude", {"input_tokens": 10, "output_tokens": 4})
    assert fake_tokens.recorded == [("claude", "input_tokens", 10), ("claude", "output_tokens", 4)]


@pytest.mark.parametrize("usage", [None, {}])
def test_record_usage_empty_records_nothing(app_mod, fake_tokens, usage):
    app_mod._record_usage("claude", usage)
    assert fake_tokens.recorded == []


def test_record_usage_skips_junk_but_keeps_zero_and_cap(app_mod, fake_tokens):
    app_mod._record_usage(
        "gemini",
        {
            "bool": True,
            "float": 3.0,
            "string": "5",
            "negative": -1,
            "over_cap": 100_000_001,
            "none": None,
            "zero": 0,
            "at_cap": 100_000_000,
        },
    )
    assert fake_tokens.recorded == [("gemini", "zero", 0), ("gemini", "at_cap", 100_000_000)]


# ---------------------------------------------------------------- redirect
@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_no_redirect_refuses_every_redirect_code(app_mod, code):
    headers = {"Location": "https://elsewhere.example/", "Authorization": "Bearer secret"}
    handler = app_mod._NoRedirect()
    result = handler.redirect_request(bare_request(), None, code, "Redirect", headers, headers["Location"])
    assert result is None
    assert headers == {"Location": "https://elsewhere.example/", "Authorization": "Bearer secret"}


# ---------------------------------------------------------------- deadline / timeout
def test_deadline_default_is_120_seconds_out(app_mod, monkeypatch):
    install_fake_time(app_mod, monkeypatch, 1000.0)
    assert app_mod._deadline() == 1120.0


def test_deadline_honours_env(app_mod, monkeypatch):
    install_fake_time(app_mod, monkeypatch, 1000.0)
    monkeypatch.setenv("TOTAL_DEADLINE_SECONDS", "30")
    assert app_mod._deadline() == 1030.0


@pytest.mark.parametrize("value", ["abc", "1", "901"])
def test_deadline_invalid_env_is_config_error(app_mod, monkeypatch, value):
    monkeypatch.setenv("TOTAL_DEADLINE_SECONDS", value)
    with pytest.raises(app_mod.ConfigError):
        app_mod._deadline()


def test_timeout_without_deadline_uses_env(app_mod, monkeypatch):
    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", "7")
    assert app_mod._timeout(None) == 7.0


def test_timeout_without_deadline_defaults_to_60(app_mod, monkeypatch):
    monkeypatch.delenv("REQUEST_TIMEOUT_SECONDS", raising=False)
    assert app_mod._timeout(None) == 60.0


def test_timeout_capped_by_remaining_deadline(app_mod, monkeypatch):
    install_fake_time(app_mod, monkeypatch, 1000.0)
    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", "60")
    assert app_mod._timeout(1010.0) == 10.0


def test_timeout_uses_base_when_deadline_is_far(app_mod, monkeypatch):
    install_fake_time(app_mod, monkeypatch, 1000.0)
    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", "60")
    assert app_mod._timeout(2000.0) == 60.0


@pytest.mark.parametrize("deadline", [999.0, 1000.0])
def test_timeout_expired_deadline_raises(app_mod, monkeypatch, deadline):
    install_fake_time(app_mod, monkeypatch, 1000.0)
    with pytest.raises(app_mod.ProviderError, match="total deadline exceeded"):
        app_mod._timeout(deadline)


@pytest.mark.parametrize("value", ["abc", "0", "601"])
def test_timeout_invalid_env_is_config_error(app_mod, monkeypatch, value):
    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", value)
    with pytest.raises(app_mod.ConfigError):
        app_mod._timeout(None)


# ---------------------------------------------------------------- retry-after
@pytest.mark.parametrize(
    "headers,expected",
    [
        ({}, 1),
        ({"Retry-After": "5"}, 5),
        ({"Retry-After": 5}, 5),
        ({"Retry-After": " 12 "}, 12),
        ({"Retry-After": "0"}, 1),
        ({"Retry-After": "-3"}, 1),
        ({"Retry-After": "300"}, 300),
        ({"Retry-After": "301"}, 300),
        ({"Retry-After": "9999"}, 300),
        ({"Retry-After": "garbage"}, 1),
        ({"Retry-After": "2.5"}, 1),
        ({"Retry-After": ""}, 1),
        ({"Retry-After": None}, 1),
        # Numeric Retry-After only (README): an HTTP-date falls back to 1.
        ({"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}, 1),
        (None, 1),
        (object(), 1),
    ],
)
def test_retry_after_parsing_and_clamping(app_mod, headers, expected):
    assert app_mod._retry_after(headers) == expected


def test_retry_after_header_lookup_is_case_insensitive_for_real_headers(app_mod):
    headers = Message()
    headers["retry-after"] = "42"
    assert app_mod._retry_after(headers) == 42


# ---------------------------------------------------------------- _open
def test_open_success_returns_response_with_env_timeout(app_mod, monkeypatch):
    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", "7")
    response = SizedResponse(b"{}")
    calls = install_urlopen(app_mod, monkeypatch, [response])
    request = bare_request()
    assert app_mod._open(request, None) is response
    assert calls == [(request, 7.0)]


def test_open_429_raises_rate_limit_with_retry_after_and_no_retry(app_mod, monkeypatch):
    sleeps = install_fake_time(app_mod, monkeypatch, 0.0)
    calls = install_urlopen(app_mod, monkeypatch, [http_error(429, "42")])
    with pytest.raises(app_mod.ProviderRateLimit) as excinfo:
        app_mod._open(bare_request(), None)
    assert excinfo.value.retry_after == 42
    assert str(excinfo.value) == "provider rate limited"
    assert isinstance(excinfo.value.__cause__, HTTPError)
    assert excinfo.value.__cause__.code == 429
    assert len(calls) == 1
    assert sleeps == []


@pytest.mark.parametrize("header,expected", [(None, 1), ("garbage", 1), ("9999", 300), ("0", 1)])
def test_open_429_retry_after_fallbacks(app_mod, monkeypatch, header, expected):
    install_urlopen(app_mod, monkeypatch, [http_error(429, header)])
    with pytest.raises(app_mod.ProviderRateLimit) as excinfo:
        app_mod._open(bare_request(), None)
    assert excinfo.value.retry_after == expected


@pytest.mark.parametrize("code", [400, 401, 403, 404, 500, 502, 503, 302])
def test_open_http_errors_map_to_provider_error_without_retry(app_mod, monkeypatch, code):
    # 302 included: a refused redirect surfaces from urllib as HTTPError.
    sleeps = install_fake_time(app_mod, monkeypatch, 0.0)
    calls = install_urlopen(app_mod, monkeypatch, [http_error(code)])
    with pytest.raises(app_mod.ProviderError, match=f"provider HTTP {code}") as excinfo:
        app_mod._open(bare_request(), None)
    assert type(excinfo.value) is app_mod.ProviderError
    assert excinfo.value.__cause__.code == code
    assert len(calls) == 1
    assert sleeps == []


@pytest.mark.parametrize(
    "make_error",
    [lambda: URLError("dns failed"), lambda: ConnectionError("reset by peer")],
)
def test_open_retries_once_on_connection_error_then_succeeds(app_mod, monkeypatch, make_error):
    sleeps = install_fake_time(app_mod, monkeypatch, 0.0)
    response = SizedResponse(b"{}")
    calls = install_urlopen(app_mod, monkeypatch, [make_error(), response])
    request = bare_request()
    assert app_mod._open(request, None) is response
    assert [call[0] for call in calls] == [request, request]
    assert sleeps == [0.25]


@pytest.mark.parametrize(
    "make_error",
    [lambda: URLError("dns failed"), lambda: ConnectionError("reset by peer")],
)
def test_open_connection_error_twice_raises_connection_failed(app_mod, monkeypatch, make_error):
    sleeps = install_fake_time(app_mod, monkeypatch, 0.0)
    calls = install_urlopen(app_mod, monkeypatch, [make_error(), make_error()])
    with pytest.raises(app_mod.ProviderError, match="provider connection failed") as excinfo:
        app_mod._open(bare_request(), None)
    assert isinstance(excinfo.value.__cause__, (URLError, ConnectionError))
    assert len(calls) == 2
    assert sleeps == [0.25]


@pytest.mark.parametrize("error", [TimeoutError("slow"), OSError("socket gone"), PermissionError("denied")])
def test_open_timeout_and_os_errors_are_not_retried(app_mod, monkeypatch, error):
    sleeps = install_fake_time(app_mod, monkeypatch, 0.0)
    calls = install_urlopen(app_mod, monkeypatch, [error])
    with pytest.raises(app_mod.ProviderError, match="provider request failed") as excinfo:
        app_mod._open(bare_request(), None)
    assert excinfo.value.__cause__ is error
    assert len(calls) == 1
    assert sleeps == []


def test_open_expired_deadline_never_calls_urlopen(app_mod, monkeypatch):
    install_fake_time(app_mod, monkeypatch, 100.0)
    calls = install_urlopen(app_mod, monkeypatch, [SizedResponse(b"{}")])
    with pytest.raises(app_mod.ProviderError, match="total deadline exceeded"):
        app_mod._open(bare_request(), 99.0)
    assert calls == []


def test_open_retry_uses_remaining_deadline_as_timeout(app_mod, monkeypatch):
    sleeps = install_fake_time(app_mod, monkeypatch, 0.0)
    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", "60")
    response = SizedResponse(b"{}")
    calls = install_urlopen(app_mod, monkeypatch, [URLError("dns failed"), response])
    assert app_mod._open(bare_request(), 10.0) is response
    assert [timeout for _, timeout in calls] == [10.0, 10.0]
    assert sleeps == [0.25]


def test_open_does_not_retry_when_deadline_passes_during_first_attempt(app_mod, monkeypatch):
    # monotonic: _timeout sees 0 (deadline 10 is fine), the retry check sees 11.
    moments = iter([0.0, 11.0])
    sleeps = install_fake_time(app_mod, monkeypatch, lambda: next(moments))
    calls = install_urlopen(app_mod, monkeypatch, [URLError("dns failed"), SizedResponse(b"{}")])
    with pytest.raises(app_mod.ProviderError, match="provider connection failed"):
        app_mod._open(bare_request(), 10.0)
    assert len(calls) == 1
    assert sleeps == []


# ---------------------------------------------------------------- _post_json
def test_post_json_success_request_shape_and_size_probe(app_mod, monkeypatch):
    response = SizedResponse(json.dumps({"answer": 42}).encode())
    calls = install_urlopen(app_mod, monkeypatch, [response])
    data = app_mod._post_json(URL, {"prompt": "hi"}, {"Authorization": "Bearer secret", "X-Custom": "v"})
    assert data == {"answer": 42}
    request, timeout = calls[0]
    assert request.full_url == URL
    assert request.get_method() == "POST"
    assert json.loads(request.data) == {"prompt": "hi"}
    assert request.get_header("Content-type") == "application/json"
    assert request.get_header("Authorization") == "Bearer secret"
    assert request.get_header("X-custom") == "v"
    assert timeout == 60.0
    # Default cap is 1_000_000; the read probes one byte past it.
    assert response.read_sizes == [1_000_001]
    assert response.entered is True
    assert response.closed is True


def test_post_json_caller_content_type_overrides_default(app_mod, monkeypatch):
    calls = install_urlopen(app_mod, monkeypatch, [SizedResponse(b"{}")])
    app_mod._post_json(URL, {}, {"Content-Type": "application/vnd.example+json"})
    assert calls[0][0].get_header("Content-type") == "application/vnd.example+json"


def test_post_json_supports_minimal_fakes_without_read_size(app_mod, monkeypatch):
    # conftest FakeResponse.read() takes no size argument.
    with patch.object(app_mod, "urlopen", return_value=FakeResponse({"ok": True})):
        assert app_mod._post_json(URL, {}, {}) == {"ok": True}


def test_post_json_deadline_caps_timeout(app_mod, monkeypatch):
    install_fake_time(app_mod, monkeypatch, 0.0)
    calls = install_urlopen(app_mod, monkeypatch, [SizedResponse(b"{}")])
    app_mod._post_json(URL, {}, {}, deadline=5.0)
    assert calls[0][1] == 5.0


def test_post_json_response_exactly_at_cap_is_accepted(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_RESPONSE_BYTES", "1024")
    payload = json.dumps({"x": ""}).encode()
    payload = json.dumps({"x": "a" * (1024 - len(payload))}).encode()
    assert len(payload) == 1024
    response = SizedResponse(payload)
    install_urlopen(app_mod, monkeypatch, [response])
    data = app_mod._post_json(URL, {}, {})
    assert data == {"x": "a" * (1024 - len(json.dumps({"x": ""}).encode()))}
    assert response.read_sizes == [1025]
    assert response.closed is True


def test_post_json_response_over_cap_is_rejected(app_mod, monkeypatch):
    monkeypatch.setenv("MAX_RESPONSE_BYTES", "1024")
    payload = json.dumps({"x": "a" * 2000}).encode()
    response = SizedResponse(payload)
    install_urlopen(app_mod, monkeypatch, [response])
    with pytest.raises(app_mod.ProviderError, match="provider response too large"):
        app_mod._post_json(URL, {}, {})
    assert response.read_sizes == [1025]
    assert response.closed is True


@pytest.mark.parametrize("payload", [b"not json", b"", b"\xff\xfe\x00", b"<html>gateway error</html>"])
def test_post_json_malformed_bodies_are_rejected(app_mod, monkeypatch, payload):
    response = SizedResponse(payload)
    install_urlopen(app_mod, monkeypatch, [response])
    with pytest.raises(app_mod.ProviderError, match="malformed provider response"):
        app_mod._post_json(URL, {}, {})
    assert response.closed is True


def test_post_json_non_bytes_body_is_malformed(app_mod, monkeypatch):
    install_urlopen(app_mod, monkeypatch, [SizedResponse('{"ok": true}')])
    with pytest.raises(app_mod.ProviderError, match="malformed provider response"):
        app_mod._post_json(URL, {}, {})


@pytest.mark.parametrize("payload", [b"[]", b'"text"', b"123", b"null", b"true"])
def test_post_json_non_object_json_is_rejected(app_mod, monkeypatch, payload):
    install_urlopen(app_mod, monkeypatch, [SizedResponse(payload)])
    with pytest.raises(app_mod.ProviderError, match="malformed provider response"):
        app_mod._post_json(URL, {}, {})


def test_post_json_propagates_rate_limit(app_mod, monkeypatch):
    install_urlopen(app_mod, monkeypatch, [http_error(429, "9")])
    with pytest.raises(app_mod.ProviderRateLimit) as excinfo:
        app_mod._post_json(URL, {}, {})
    assert excinfo.value.retry_after == 9


def test_post_json_propagates_http_500(app_mod, monkeypatch):
    install_urlopen(app_mod, monkeypatch, [http_error(500)])
    with pytest.raises(app_mod.ProviderError, match="provider HTTP 500"):
        app_mod._post_json(URL, {}, {})


def test_post_json_propagates_timeout_mapping(app_mod, monkeypatch):
    install_urlopen(app_mod, monkeypatch, [TimeoutError("slow")])
    with pytest.raises(app_mod.ProviderError, match="provider request failed"):
        app_mod._post_json(URL, {}, {})


@pytest.mark.parametrize("value", ["abc", "10", "50000001"])
def test_post_json_invalid_cap_env_fails_before_network(app_mod, monkeypatch, value):
    monkeypatch.setenv("MAX_RESPONSE_BYTES", value)
    calls = install_urlopen(app_mod, monkeypatch, [SizedResponse(b"{}")])
    with pytest.raises(app_mod.ConfigError):
        app_mod._post_json(URL, {}, {})
    assert calls == []


# ---------------------------------------------------------------- _request
def test_request_returns_open_response_unread_for_streaming_caller(app_mod, monkeypatch):
    response = SizedResponse(b'{"stream": true}')
    calls = install_urlopen(app_mod, monkeypatch, [response])
    returned = app_mod._request(URL, {"prompt": "hi"}, {"Authorization": "Bearer secret"})
    assert returned is response
    assert response.read_sizes == []
    assert response.entered is False
    assert response.closed is False
    request, timeout = calls[0]
    assert request.full_url == URL
    assert request.get_method() == "POST"
    assert json.loads(request.data) == {"prompt": "hi"}
    assert request.get_header("Content-type") == "application/json"
    assert request.get_header("Authorization") == "Bearer secret"
    assert timeout == 60.0


def test_request_deadline_caps_timeout(app_mod, monkeypatch):
    install_fake_time(app_mod, monkeypatch, 0.0)
    calls = install_urlopen(app_mod, monkeypatch, [SizedResponse(b"{}")])
    app_mod._request(URL, {}, {}, deadline=3.0)
    assert calls[0][1] == 3.0


def test_request_propagates_http_error_mapping(app_mod, monkeypatch):
    install_urlopen(app_mod, monkeypatch, [http_error(503)])
    with pytest.raises(app_mod.ProviderError, match="provider HTTP 503"):
        app_mod._request(URL, {}, {})


def test_request_propagates_rate_limit(app_mod, monkeypatch):
    install_urlopen(app_mod, monkeypatch, [http_error(429, "17")])
    with pytest.raises(app_mod.ProviderRateLimit) as excinfo:
        app_mod._request(URL, {}, {})
    assert excinfo.value.retry_after == 17
