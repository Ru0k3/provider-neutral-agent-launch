"""Provider-neutral agent service: security, streaming, metrics, shared memory.

Blocking I/O note: provider calls use synchronous urllib on purpose (smallest
deployable example). Concurrency is bounded by a semaphore and every request
has a total deadline, so a slow provider cannot pile up unbounded threads.
An async rewrite would add a dependency and complexity for no contract gain.

System-prompt note: ``system`` in a request is caller-controlled. Treat it as
untrusted input, exactly like ``input``. Never put secrets, keys, or private
instructions in it; anything there can be overridden or extracted by callers.

Trust boundary: X-User-ID is a caller-supplied label, not authentication.
Only a trusted gateway that strips/sets it from a verified identity may
expose it; otherwise any key holder can name another subject. Approval of
side-effecting tools is by tool name in this example; the approval callback
receives the exact arguments and production code should bind approval to
the exact payload. BASE_URL is operator config: metadata/link-local targets
are blocked, but private https endpoints are allowed for VPC deployments,
so operators must not point it at internal services. DNS rebinding is not
checked.
"""

import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

import redis
from fastapi import FastAPI, HTTPException, Response
from fastapi import Request as FastAPIRequest
from fastapi.responses import StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field

logger = logging.getLogger("agent")
# Docs/OpenAPI are disabled: this is a service API, not a public playground.
app = FastAPI(title="Provider-Neutral Agent Example", docs_url=None, redoc_url=None, openapi_url=None)
REQUESTS = Counter("agent_requests_total", "Agent requests", ["endpoint", "provider", "status"])
ERRORS = Counter("agent_errors_total", "Agent errors", ["endpoint", "provider", "error_type"])
LATENCY = Histogram("agent_request_latency_seconds", "Agent request latency", ["endpoint", "provider"])
TOKENS = Counter("agent_tokens_total", "Provider-reported tokens", ["provider", "direction"])

PROVIDERS = {"mock", "gemini", "claude", "ollama", "openai_compatible"}
_MODEL_ENV = {"gemini": "GEMINI_MODEL", "claude": "CLAUDE_MODEL", "ollama": "OLLAMA_MODEL",
              "openai_compatible": "OPENAI_COMPATIBLE_MODEL"}
# Defaults verified against official model pages 23 Dec 2026; re-check
# provider deprecation pages before production and pin via *_MODEL env.
_MODEL_DEFAULT = {"gemini": "gemini-3.8-flash", "claude": "claude-sonnet-5-6",
                  "ollama": "gemma4:e4b", "openai_compatible": "local-model", "mock": "mock"}
_METADATA_HOSTS = {"metadata.google.internal", "metadata", "instance-data"}
_COMPOSE_HOSTS = {"ollama", "host.docker.internal"}


# ---------------------------------------------------------------- errors
class ProviderError(Exception):
    """Typed provider failure. Message is for logs only, never the client."""


class ProviderRefusal(ProviderError):
    pass


class StructuredOutputError(ProviderError):
    pass


class ProviderRateLimit(ProviderError):
    def __init__(self, retry_after: int = 1):
        super().__init__("provider rate limited")
        self.retry_after = max(1, min(int(retry_after), 300))


class ConfigError(Exception):
    """Operator misconfiguration (missing/invalid env). Maps to 503."""


class DependencyError(Exception):
    """Shared dependency (Redis) unavailable. Maps to 503."""


# ---------------------------------------------------------------- config
def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off", ""}:
        return False
    raise ConfigError(f"{name} must be a boolean")


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if not lo <= value <= hi:
        raise ConfigError(f"{name} must be between {lo} and {hi}")
    return value


def _env_float(name: str, default: float, lo: float, hi: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number") from exc
    if not lo <= value <= hi:
        raise ConfigError(f"{name} must be between {lo} and {hi}")
    return value


def _provider() -> str:
    provider = os.getenv("PROVIDER", "mock").strip().lower()
    if provider not in PROVIDERS:
        raise ValueError(f"Unsupported PROVIDER: {provider}")
    return provider


def _model(provider: str) -> str:
    if provider not in _MODEL_DEFAULT:
        raise ValueError(f"Unsupported PROVIDER: {provider}")
    env_name = _MODEL_ENV.get(provider)
    model = (os.getenv(env_name) if env_name else None) or os.getenv("MODEL") or _MODEL_DEFAULT[provider]
    if len(model) > 200 or any(ord(c) < 32 for c in model):
        raise ConfigError("model name is invalid")
    return model


def _require_env(name: str) -> str:
    value = os.getenv(name)
    if not value or not value.strip():
        raise ConfigError(f"{name} is not configured")
    return value


def _max_tokens() -> int:
    return _env_int("MAX_TOKENS", 512, 1, 32768)


def _api_keys() -> dict[str, str]:
    raw = os.getenv("AGENT_API_KEYS")
    if raw is None or not raw.strip():
        return {}
    try:
        values = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConfigError("AGENT_API_KEYS must be a JSON object mapping tenant IDs to SHA-256 key hashes") from exc
    if not isinstance(values, dict):
        raise ConfigError("AGENT_API_KEYS must be a JSON object mapping tenant IDs to SHA-256 key hashes")
    keys: dict[str, str] = {}
    seen_hashes: set[str] = set()
    for tenant, value in values.items():
        tenant = str(tenant)
        digest = str(value).removeprefix("sha256:").lower()
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", tenant):
            raise ConfigError("AGENT_API_KEYS contains an invalid tenant ID")
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ConfigError("AGENT_API_KEYS values must be SHA-256 hex hashes")
        if digest in seen_hashes:
            raise ConfigError("AGENT_API_KEYS contains a duplicate key hash")
        seen_hashes.add(digest)
        keys[tenant] = digest
    return keys


def validate_base_url(url: str) -> str:
    """https everywhere except loopback / compose service hosts; no metadata."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removesuffix(".")
    if (parsed.scheme not in {"https", "http"} or not host or parsed.username
            or parsed.password or parsed.fragment or parsed.query):
        raise ConfigError("BASE_URL is invalid")
    if re.fullmatch(r"[0-9.]+|0[xX][0-9a-fA-F]+", host):
        # Decimal/octal/hex IP spellings bypass ipaddress checks; only the
        # canonical dotted-quad / IPv6 forms parsed below are allowed.
        try:
            ipaddress.IPv4Address(host)
        except ValueError as exc:
            raise ConfigError("BASE_URL is invalid") from exc
    try:
        _ = parsed.port  # raises on a non-numeric or out-of-range port
    except ValueError as exc:
        raise ConfigError("BASE_URL is invalid") from exc
    if host in _METADATA_HOSTS:
        raise ConfigError("BASE_URL must not point at a metadata endpoint")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    effective = getattr(ip, "ipv4_mapped", None) or ip  # ::ffff:a.b.c.d is that IPv4
    if effective is not None and (effective.is_link_local or effective.is_multicast
                                  or effective.is_unspecified
                                  or str(effective) in {"100.100.100.200", "fd00:ec2::254"}):
        raise ConfigError("BASE_URL must not point at a metadata/link-local address")
    if parsed.scheme == "http":
        loopback = host == "localhost" or (effective is not None and effective.is_loopback)
        compose = host in _COMPOSE_HOSTS  # exact names only, not any intranet host
        if not (loopback or compose):
            raise ConfigError("BASE_URL must use https except for loopback/compose hosts")
    return url.rstrip("/")


def _base_url(default: str) -> str:
    return validate_base_url(os.getenv("BASE_URL", default))


def validate_config() -> None:
    """Fail fast at startup on bad operator config instead of per-request 500s."""
    provider = _provider()
    _api_keys()
    _env_bool("REQUIRE_API_KEY")
    _env_int("MAX_TOKENS", 512, 1, 32768)
    _env_int("RATE_LIMIT_REQUESTS_PER_MINUTE", 60, 1, 100000)
    _env_int("MAX_CONVERSATION_TURNS", 20, 1, 200)
    _env_int("CONVERSATION_TTL_SECONDS", 86400, 60, 2592000)
    _env_float("REQUEST_TIMEOUT_SECONDS", 60.0, 1.0, 600.0)
    _env_float("TOTAL_DEADLINE_SECONDS", 120.0, 5.0, 900.0)
    _env_int("MAX_CONCURRENCY", 8, 1, 256)
    _env_int("MAX_TOOL_ROUNDS", 4, 0, 8)
    _env_int("MAX_OUTPUT_CHARS", 64000, 100, 1000000)
    _env_int("MAX_HISTORY_CHARS", 64000, 1000, 1000000)
    _env_int("MAX_RESPONSE_BYTES", 1000000, 1024, 50000000)
    _env_int("MAX_LOCAL_CONVERSATIONS", 1000, 10, 100000)
    _env_int("FAILED_AUTH_LIMIT_PER_MINUTE", 20, 1, 10000)
    if os.getenv("BASE_URL"):
        validate_base_url(os.environ["BASE_URL"])
    if os.getenv("REDIS_URL"):
        if urlparse(os.environ["REDIS_URL"]).scheme not in {"redis", "rediss"}:
            raise ConfigError("REDIS_URL must use redis:// or rediss://")
    _model(provider)


# ---------------------------------------------------------------- redis (shared, timed)
_redis_cache: dict[str, Any] = {}
_redis_lock = threading.Lock()


def _redis_client() -> Any | None:
    url = os.getenv("REDIS_URL")
    if not url:
        return None
    with _redis_lock:
        if _redis_cache.get("url") != url:
            client = redis.Redis.from_url(
                url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2,
                health_check_interval=30)
            _redis_cache.update(url=url, client=client)  # only after success
        return _redis_cache["client"]


# ---------------------------------------------------------------- history
# Typed items internally: {"type": "text", "role": ..., "content": ...} plus
# tool_call / tool_result items during a tool loop. Plain {role, content}
# dicts from older stored history are accepted and normalized.
def _normalize_history(history: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not isinstance(history, list):
        return items
    for item in history:
        if not isinstance(item, dict):
            continue
        role, content = item.get("role"), item.get("content")
        if role in {"user", "assistant"} and isinstance(content, str):
            items.append({"type": "text", "role": role, "content": content[:32000]})
    return items


def _trim_history(items: list[dict[str, Any]], max_turns: int) -> list[dict[str, Any]]:
    if max_turns <= 0:
        return []
    items = items[-(max_turns * 2):]
    max_chars = _env_int("MAX_HISTORY_CHARS", 64000, 1000, 1000000)
    while len(items) > 2 and sum(len(i.get("content", "")) for i in items) > max_chars:
        items = items[2:]
    return items


class ConversationStore:
    """Redis for multi-instance deployments, bounded memory for local dev."""

    def __init__(self, max_turns: int = 20):
        self.max_turns = max_turns
        self._local: OrderedDict[tuple[str, str, str], list[dict[str, Any]]] = OrderedDict()
        self._lock = threading.Lock()
        self.ttl = _env_int("CONVERSATION_TTL_SECONDS", 86400, 60, 2592000)

    @property
    def _redis(self) -> Any | None:
        return _redis_client()

    def _key(self, tenant: str, subject: str, conversation_id: str) -> str:
        parts = "".join(f"{len(part)}:{part}" for part in (tenant, subject, conversation_id))
        digest = hashlib.sha256(parts.encode()).hexdigest()
        return f"agent:conversation:{digest}"

    def get(self, tenant: str, conversation_id: str | None, subject: str = "default") -> list[dict[str, Any]]:
        if not conversation_id:
            return []
        client = self._redis
        if client:
            try:
                raw = client.get(self._key(tenant, subject, conversation_id))
            except redis.RedisError as exc:
                raise DependencyError("conversation store unavailable") from exc
            if not raw:
                return []
            try:
                return _trim_history(_normalize_history(json.loads(raw)), self.max_turns)
            except (json.JSONDecodeError, TypeError):
                return []  # corrupt stored value: start fresh, never crash
        with self._lock:
            return [{**i, "content": i.get("content", "")[:32000]}
                    for i in self._local.get((tenant, subject, conversation_id), [])]

    def append(self, tenant: str, conversation_id: str | None, user_input: str,
               assistant_output: str, subject: str = "default", replace: bool = False) -> None:
        """Atomic append: lock locally, WATCH/MULTI in Redis. Raises DependencyError."""
        if not conversation_id:
            return
        new_items = [{"type": "text", "role": "user", "content": user_input[:32000]},
                     {"type": "text", "role": "assistant", "content": assistant_output[:32000]}]
        client = self._redis
        if client:
            key = self._key(tenant, subject, conversation_id)
            try:
                with client.pipeline() as pipe:
                    for _ in range(3):
                        try:
                            pipe.watch(key)
                            raw = None if replace else pipe.get(key)
                            try:
                                history = _normalize_history(json.loads(raw)) if raw else []
                            except (json.JSONDecodeError, TypeError):
                                history = []  # corrupt stored value: start fresh
                            history = _trim_history(history + new_items, self.max_turns)
                            pipe.multi()
                            pipe.set(key, json.dumps(history), ex=self.ttl)
                            pipe.execute()
                            return
                        except redis.WatchError:
                            continue
                    raise DependencyError("conversation store contention")
            except redis.RedisError as exc:
                raise DependencyError("conversation store unavailable") from exc
        with self._lock:
            local_key = (tenant, subject, conversation_id)
            history = [] if replace else list(self._local.get(local_key, []))
            self._local[local_key] = _trim_history(history + new_items, self.max_turns)
            self._local.move_to_end(local_key)
            cap = _env_int("MAX_LOCAL_CONVERSATIONS", 1000, 10, 100000)
            while len(self._local) > cap:
                self._local.popitem(last=False)

    def clear(self, tenant: str, conversation_id: str | None, subject: str = "default") -> None:
        if not conversation_id:
            return
        client = self._redis
        if client:
            try:
                client.delete(self._key(tenant, subject, conversation_id))
            except redis.RedisError as exc:
                raise DependencyError("conversation store unavailable") from exc
        else:
            with self._lock:
                self._local.pop((tenant, subject, conversation_id), None)


class RateLimiter:
    """Fixed-window limiter; atomic INCR+expire via pipeline in Redis."""

    def __init__(self, limit: int | None = None, env_name: str = "RATE_LIMIT_REQUESTS_PER_MINUTE"):
        self.limit = limit if limit is not None else _env_int(env_name, 60, 1, 100000)
        self._local: dict[str, tuple[int, int]] = {}
        self._lock = threading.Lock()

    @property
    def _redis(self) -> Any | None:
        return _redis_client()

    def _count(self, key: str, record: bool) -> int:
        window = int(time.time() // 60)
        redis_key = f"agent:rate:{hashlib.sha256(key.encode()).hexdigest()}:{window}"
        client = self._redis
        if client:
            try:
                if not record:
                    try:
                        return int(client.get(redis_key) or 0)
                    except (TypeError, ValueError) as exc:
                        raise DependencyError("rate limiter unavailable") from exc
                with client.pipeline() as pipe:
                    pipe.incr(redis_key)
                    pipe.expire(redis_key, 61)
                    return int(pipe.execute()[0])
            except redis.RedisError as exc:
                raise DependencyError("rate limiter unavailable") from exc
        with self._lock:
            if len(self._local) > 10000:  # bound memory: drop stale windows
                self._local = {k: v for k, v in self._local.items() if v[0] == window}
            prev_window, prev_count = self._local.get(key, (window, 0))
            count = prev_count if prev_window == window else 0
            if record:
                count += 1
                self._local[key] = (window, count)
            return count

    def allow(self, key: str) -> tuple[bool, int]:
        count = self._count(key, record=True)
        return count <= self.limit, max(1, 60 - int(time.time() % 60))

    def peek_exceeded(self, key: str) -> bool:
        return self._count(key, record=False) >= self.limit

    def record(self, key: str) -> None:
        self._count(key, record=True)


store = ConversationStore(max_turns=_env_int("MAX_CONVERSATION_TURNS", 20, 1, 200))
rate_limiter = RateLimiter()
failed_auth_limiter = RateLimiter(limit=_env_int("FAILED_AUTH_LIMIT_PER_MINUTE", 20, 1, 10000))
_semaphore: threading.BoundedSemaphore | None = None
_semaphore_lock = threading.Lock()


def _concurrency() -> threading.BoundedSemaphore:
    global _semaphore
    with _semaphore_lock:
        if _semaphore is None:
            _semaphore = threading.BoundedSemaphore(_env_int("MAX_CONCURRENCY", 8, 1, 256))
        return _semaphore


# ---------------------------------------------------------------- tools
@dataclass
class Tool:
    name: str
    schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], Any]
    side_effecting: bool = False
    description: str = ""


TOOLS: dict[str, Tool] = {}
_approval_callback: Callable[[str, dict[str, Any]], bool] | None = None


def register_tool(name: str, schema: dict[str, Any], handler: Callable[[dict[str, Any]], Any],
                  side_effecting: bool = False, description: str = "") -> Tool:
    """Register a neutral tool. Side-effecting tools need approval to run."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) or not callable(handler) or not isinstance(schema, dict):
        raise ValueError("invalid tool registration")
    tool = Tool(name, schema, handler, side_effecting, description or name)
    TOOLS[name] = tool
    return tool


def unregister_tool(name: str) -> None:
    TOOLS.pop(name, None)


def set_approval_callback(callback: Callable[[str, dict[str, Any]], bool] | None) -> None:
    """Approval hook for side-effecting tools. Default (None) denies them."""
    global _approval_callback
    _approval_callback = callback


register_tool("echo", {"type": "object", "properties": {"text": {"type": "string"}},
                       "required": ["text"], "additionalProperties": False},
              lambda args: str(args.get("text", "")), description="Echo text back")
register_tool("get_time", {"type": "object", "properties": {}, "additionalProperties": False},
              lambda args: datetime.now(UTC).isoformat(), description="Current UTC time")
register_tool("demo_delete", {"type": "object", "properties": {"target": {"type": "string"}},
                              "required": ["target"], "additionalProperties": False},
              lambda args: f"deleted {args.get('target', '')}", side_effecting=True,
              description="Demo side-effecting tool (denied without approval)")


def _validate_instance(value: Any, schema: Any) -> bool:
    """Small JSON-Schema subset check for tool args and structured output.

    Covers type/const/enum, object required/properties/additionalProperties,
    array items/prefixItems and size bounds, string length/pattern, numeric
    bounds, and anyOf/oneOf/allOf/not. Unknown keywords are ignored, so a
    schema using them still needs provider-side strict mode; this check is
    the floor that stops wrong-shaped data reaching handlers/callers.
    """
    if isinstance(schema, bool):
        return schema
    if not isinstance(schema, dict):
        return True
    if "const" in schema and value != schema["const"]:
        return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    declared = schema.get("type")
    if declared is not None:
        names = declared if isinstance(declared, list) else [declared]
        checks = {"object": lambda v: isinstance(v, dict),
                  "array": lambda v: isinstance(v, list),
                  "string": lambda v: isinstance(v, str),
                  "boolean": lambda v: isinstance(v, bool),
                  "null": lambda v: v is None,
                  "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
                  "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)}
        if not any(name in checks and checks[name](value) for name in names):
            return False
    if isinstance(value, dict):
        required = schema.get("required", [])
        if not isinstance(required, list) or any(key not in value for key in required):
            return False
        properties = _as_dict(schema.get("properties"))
        for key, subschema in properties.items():
            if key in value and not _validate_instance(value[key], subschema):
                return False
        additional = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key not in properties and not _validate_instance(item, additional):
                return False
    if isinstance(value, list):
        min_items = schema.get("minItems", 0)
        max_items = schema.get("maxItems", 1 << 30)
        if not isinstance(min_items, int) or not isinstance(max_items, int):
            return False
        if len(value) < min_items or len(value) > max_items:
            return False
        for item, subschema in zip(value, schema.get("prefixItems", []), strict=False):
            if not _validate_instance(item, subschema):
                return False
        if "items" in schema and not all(_validate_instance(i, schema["items"]) for i in value):
            return False
    if isinstance(value, str):
        min_len = schema.get("minLength", 0)
        max_len = schema.get("maxLength", 1 << 30)
        if not isinstance(min_len, int) or not isinstance(max_len, int):
            return False
        if len(value) < min_len or len(value) > max_len:
            return False
        if "pattern" in schema:
            pattern = schema["pattern"]
            if not isinstance(pattern, str) or len(pattern) > 200:
                return False
            try:
                if not re.search(pattern, value):
                    return False
            except re.error:
                return False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < schema.get("minimum", -float("inf")) or value > schema.get("maximum", float("inf")):
            return False
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            return False
        if "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]:
            return False
    for keyword in ("anyOf", "oneOf", "allOf"):
        if keyword in schema and not isinstance(schema[keyword], list):
            return False
    if "anyOf" in schema and not any(_validate_instance(value, sub) for sub in schema["anyOf"]):
        return False
    if "oneOf" in schema and sum(_validate_instance(value, sub) for sub in schema["oneOf"]) != 1:
        return False
    if "allOf" in schema and not all(_validate_instance(value, sub) for sub in schema["allOf"]):
        return False
    if "not" in schema and _validate_instance(value, schema["not"]):
        return False
    return True


def _execute_tool(name: str, args: Any, approved: set[str] | None) -> tuple[str, dict[str, Any]]:
    """Returns (result_text_for_model, tool_event). Never raises, never leaks."""
    if not isinstance(args, dict):
        args = {}
    event: dict[str, Any] = {"name": name, "args": args}
    tool = TOOLS.get(name)
    if tool is None:
        event.update(status="error", result="unknown tool")
        return "unknown tool", event
    if not _validate_instance(args, tool.schema):
        event.update(status="error", result="invalid tool arguments")
        return "invalid tool arguments", event
    if tool.side_effecting:
        allowed = name in (approved or set())
        if not allowed and _approval_callback is not None:
            try:
                allowed = bool(_approval_callback(name, args))
            except Exception:
                allowed = False
        if not allowed:
            event.update(status="denied", result="approval required")
            return "denied: approval required", event
    try:
        result = tool.handler(args)
        text = result if isinstance(result, str) else json.dumps(result)
    except Exception:
        event.update(status="error", result="tool error")
        return "tool error", event
    text = text[:8000]
    event.update(status="ok", result=text)
    return text, event


def _selected_tools(names: list[str] | None) -> list[Tool]:
    if not names:
        return []
    tools = []
    for name in names:
        if name not in TOOLS:
            raise ValueError(f"unknown tool: {name}")
        tools.append(TOOLS[name])
    return tools


# ---------------------------------------------------------------- result / usage
@dataclass
class AgentResult:
    output: str
    provider: str = "mock"
    model: str = "mock"
    usage: dict[str, int] = field(default_factory=dict)
    tool_events: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    finish_reason: str | None = None
    structured_output: Any = None
    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex)


def _clean_usage(raw: Any, mapping: dict[str, str]) -> dict[str, int]:
    """Normalize to prompt/completion (+cache/reasoning); drop junk values."""
    usage: dict[str, int] = {}
    if not isinstance(raw, dict):
        return usage
    for source, target in mapping.items():
        value = raw.get(source)
        if isinstance(value, bool):
            continue
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if isinstance(value, int) and 0 <= value <= 100_000_000:
            usage[target] = value
    return usage


def _record_usage(provider: str, usage: dict[str, int] | None) -> None:
    for direction, value in (usage or {}).items():
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100_000_000:
            TOKENS.labels(provider, direction).inc(value)


# ---------------------------------------------------------------- http layer
class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None  # refuse: auth headers must never follow a redirect


# Module-level name so tests can patch app.urlopen.
urlopen = build_opener(_NoRedirect).open


def _deadline() -> float:
    return time.monotonic() + _env_float("TOTAL_DEADLINE_SECONDS", 120.0, 5.0, 900.0)


def _timeout(deadline: float | None) -> float:
    base = _env_float("REQUEST_TIMEOUT_SECONDS", 60.0, 1.0, 600.0)
    if deadline is None:
        return base
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ProviderError("total deadline exceeded")
    return min(base, remaining)


def _retry_after(headers: Any) -> int:
    try:
        return max(1, min(int(headers.get("Retry-After", "1")), 300))
    except (TypeError, ValueError, AttributeError):
        return 1


def _open(request: Request, deadline: float | None):
    """One retry on a pre-response connection error; 429 passes through."""
    for attempt in range(2):
        try:
            return urlopen(request, timeout=_timeout(deadline))
        except HTTPError as exc:
            if exc.code == 429:
                raise ProviderRateLimit(_retry_after(exc.headers)) from exc
            raise ProviderError(f"provider HTTP {exc.code}") from exc
        except (URLError, ConnectionError) as exc:
            if attempt == 0 and (deadline is None or time.monotonic() < deadline):
                time.sleep(0.25)
                continue
            raise ProviderError("provider connection failed") from exc
        except (TimeoutError, OSError) as exc:
            raise ProviderError("provider request failed") from exc


def _post_json(url: str, payload: dict[str, Any], headers: dict[str, str],
               deadline: float | None = None) -> dict[str, Any]:
    request = Request(url, data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json", **headers}, method="POST")
    cap = _env_int("MAX_RESPONSE_BYTES", 1_000_000, 1024, 50_000_000)
    with _open(request, deadline) as response:
        try:
            raw = response.read(cap + 1)
        except TypeError:  # minimal fakes with read()
            raw = response.read()
    if len(raw) > cap:
        raise ProviderError("provider response too large")
    try:
        data = json.loads(raw.decode())
    except (json.JSONDecodeError, UnicodeDecodeError, AttributeError) as exc:
        raise ProviderError("malformed provider response") from exc
    if not isinstance(data, dict):
        raise ProviderError("malformed provider response")
    return data


def _request(url: str, payload: dict[str, Any], headers: dict[str, str], deadline: float | None = None):
    request = Request(url, data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json", **headers}, method="POST")
    return _open(request, deadline)


# ---------------------------------------------------------------- provider shapes
def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _provider_messages(items: list[dict[str, Any]], provider: str) -> list[dict[str, Any]]:
    """Typed items -> provider wire messages (text items keep the old shape)."""
    messages: list[dict[str, Any]] = []
    for item in items:
        kind = item.get("type", "text")
        if provider == "gemini":
            if kind == "tool_call":
                messages.append({"role": "model", "parts": [
                    {"functionCall": {"name": item["name"], "args": item.get("args", {})}}]})
            elif kind == "tool_result":
                messages.append({"role": "user", "parts": [
                    {"functionResponse": {"name": item["name"],
                                          "response": {"result": item.get("content", "")}}}]})
            else:
                messages.append({"role": "model" if item["role"] == "assistant" else "user",
                                 "parts": [{"text": item["content"]}]})
        elif provider == "claude":
            if kind == "tool_call":
                messages.append({"role": "assistant", "content": [
                    {"type": "tool_use", "id": item.get("id") or item["name"],
                     "name": item["name"], "input": item.get("args", {})}]})
            elif kind == "tool_result":
                messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": item.get("id") or item["name"],
                     "content": item.get("content", "")}]})
            else:
                messages.append({"role": item["role"], "content": item["content"]})
        else:  # ollama / openai_compatible
            if kind == "tool_call":
                call: dict[str, Any] = {"type": "function", "function": {
                    "name": item["name"],
                    "arguments": json.dumps(item.get("args", {})) if provider == "openai_compatible"
                    else item.get("args", {})}}
                if item.get("id"):
                    call["id"] = item["id"]
                messages.append({"role": "assistant", "content": "", "tool_calls": [call]})
            elif kind == "tool_result":
                msg: dict[str, Any] = {"role": "tool", "content": item.get("content", "")}
                if provider == "ollama":
                    msg["tool_name"] = item["name"]
                elif item.get("id"):
                    msg["tool_call_id"] = item["id"]
                messages.append(msg)
            else:
                messages.append({"role": item["role"], "content": item["content"]})
    return messages


def _tool_declarations(provider: str, tools: list[Tool]) -> Any:
    if provider == "claude":
        return [{"name": t.name, "description": t.description, "input_schema": t.schema} for t in tools]
    if provider == "gemini":
        return [{"functionDeclarations": [
            {"name": t.name, "description": t.description, "parameters": t.schema} for t in tools]}]
    return [{"type": "function", "function": {"name": t.name, "description": t.description,
                                              "parameters": t.schema}} for t in tools]


def _parse_tool_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw or "{}")
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


@dataclass
class _ProviderReply:
    text: str = ""
    usage: dict[str, int] = field(default_factory=dict)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)  # {id,name,args}
    finish_reason: str | None = None


def _call_provider(provider: str, system: str, items: list[dict[str, Any]],
                   tools: list[Tool], output_schema: dict[str, Any] | None,
                   deadline: float | None) -> _ProviderReply:
    model, max_tokens = _model(provider), _max_tokens()
    if provider == "gemini":
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": _provider_messages(items, provider),
            "generationConfig": {"maxOutputTokens": max_tokens}}
        if output_schema:
            payload["generationConfig"].update(
                responseMimeType="application/json", responseSchema=output_schema)
        if tools:
            payload["tools"] = _tool_declarations(provider, tools)
        url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
               f"{quote(model, safe='')}:generateContent")
        data = _post_json(url, payload, {"x-goog-api-key": _require_env("GEMINI_API_KEY")}, deadline)
        return _parse_gemini(data)
    if provider == "claude":
        payload = {"model": model, "max_tokens": max_tokens, "system": system,
                   "messages": _provider_messages(items, provider)}
        if output_schema:
            payload["output_config"] = {"format": {"type": "json_schema", "schema": output_schema}}
        if tools:
            payload["tools"] = _tool_declarations(provider, tools)
        data = _post_json("https://api.anthropic.com/v1/messages", payload,
                          {"x-api-key": _require_env("ANTHROPIC_API_KEY"),
                           "anthropic-version": "2023-06-01"}, deadline)
        return _parse_claude(data)
    if provider == "ollama":
        payload = {"model": model, "stream": False,
                   "messages": [{"role": "system", "content": system}] + _provider_messages(items, provider),
                   "options": {"num_predict": max_tokens}}
        if output_schema:
            payload["format"] = output_schema
        if tools:
            payload["tools"] = _tool_declarations(provider, tools)
        headers = {"Authorization": f"Bearer {os.environ['OLLAMA_API_KEY']}"} if os.getenv("OLLAMA_API_KEY") else {}
        data = _post_json(f"{_base_url('http://localhost:11434/api')}/chat", payload, headers, deadline)
        return _parse_ollama(data)
    if provider == "openai_compatible":
        payload = {"model": model, "max_tokens": max_tokens,
                   "messages": [{"role": "system", "content": system}] + _provider_messages(items, provider)}
        if output_schema:
            payload["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "agent_result", "schema": output_schema, "strict": True}}
        if tools:
            payload["tools"] = _tool_declarations(provider, tools)
        headers = {"Authorization": f"Bearer {os.environ['OPENAI_COMPATIBLE_API_KEY']}"} \
            if os.getenv("OPENAI_COMPATIBLE_API_KEY") else {}
        data = _post_json(f"{_base_url('http://localhost:11434/v1')}/chat/completions",
                          payload, headers, deadline)
        return _parse_openai(data)
    raise ValueError(f"Unsupported PROVIDER: {provider}")


def _parse_gemini(data: dict[str, Any]) -> _ProviderReply:
    feedback = _as_dict(data.get("promptFeedback"))
    if feedback.get("blockReason"):
        raise ProviderRefusal("provider blocked the request")
    candidates = _as_list(data.get("candidates"))
    if not candidates or not isinstance(candidates[0], dict):
        raise ProviderError("malformed provider response")
    candidate = candidates[0]
    finish = _text(candidate.get("finishReason")) or None
    if finish in {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"}:
        raise ProviderRefusal("provider blocked the response")
    parts = _as_list(_as_dict(candidate.get("content")).get("parts"))
    text, calls = "", []
    for part in parts:
        if not isinstance(part, dict) or part.get("thought"):
            continue  # thought parts are never the answer
        if isinstance(part.get("functionCall"), dict):
            call = part["functionCall"]
            calls.append({"id": _text(call.get("id")) or None, "name": _text(call.get("name")),
                          "args": _parse_tool_args(call.get("args"))})
        else:
            text += _text(part.get("text"))
    usage = _clean_usage(data.get("usageMetadata"), {
        "promptTokenCount": "input_tokens", "candidatesTokenCount": "output_tokens",
        "thoughtsTokenCount": "reasoning_tokens", "cachedContentTokenCount": "cache_read_tokens"})
    if not text and not calls:
        raise ProviderError("malformed provider response")
    return _ProviderReply(text, usage, calls, finish)


def _parse_claude(data: dict[str, Any]) -> _ProviderReply:
    if data.get("stop_reason") == "refusal":
        raise ProviderRefusal("provider refused")
    blocks = _as_list(data.get("content"))
    if not blocks and "content" not in data:
        raise ProviderError("malformed provider response")
    text, calls = "", []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            text += _text(block.get("text"))
        elif block.get("type") == "tool_use":
            calls.append({"id": _text(block.get("id")) or None, "name": _text(block.get("name")),
                          "args": _parse_tool_args(block.get("input"))})
        # thinking blocks are ignored, never surfaced as the answer
    usage = _clean_usage(data.get("usage"), {
        "input_tokens": "input_tokens", "output_tokens": "output_tokens",
        "cache_read_input_tokens": "cache_read_tokens",
        "cache_creation_input_tokens": "cache_creation_tokens"})
    if not text and not calls:
        raise ProviderError("malformed provider response")
    return _ProviderReply(text, usage, calls, _text(data.get("stop_reason")) or None)


def _parse_ollama(data: dict[str, Any]) -> _ProviderReply:
    message = _as_dict(data.get("message"))
    if not message:
        raise ProviderError("malformed provider response")
    calls = []
    for call in _as_list(message.get("tool_calls")):
        fn = _as_dict(_as_dict(call).get("function"))
        if fn.get("name"):
            calls.append({"id": _text(_as_dict(call).get("id")) or None, "name": _text(fn["name"]),
                          "args": _parse_tool_args(fn.get("arguments"))})
    usage = _clean_usage(data, {"prompt_eval_count": "input_tokens", "eval_count": "output_tokens"})
    text = _text(message.get("content"))  # message.thinking is not the answer
    if not text and not calls:
        raise ProviderError("malformed provider response")
    return _ProviderReply(text, usage, calls, _text(data.get("done_reason")) or None)


def _parse_openai(data: dict[str, Any]) -> _ProviderReply:
    choices = _as_list(data.get("choices"))
    if not choices or not isinstance(choices[0], dict):
        raise ProviderError("malformed provider response")
    choice, message = choices[0], _as_dict(choices[0].get("message"))
    if message.get("refusal") or choice.get("finish_reason") == "content_filter":
        raise ProviderRefusal("provider refused")
    calls = []
    for call in _as_list(message.get("tool_calls")):
        fn = _as_dict(_as_dict(call).get("function"))
        if fn.get("name"):
            calls.append({"id": _text(_as_dict(call).get("id")) or None, "name": _text(fn["name"]),
                          "args": _parse_tool_args(fn.get("arguments"))})
    raw_usage = _as_dict(data.get("usage"))
    usage = _clean_usage(raw_usage, {"prompt_tokens": "input_tokens", "completion_tokens": "output_tokens",
                                     "input_tokens": "input_tokens", "output_tokens": "output_tokens"})
    usage.update(_clean_usage(raw_usage.get("prompt_tokens_details"), {"cached_tokens": "cache_read_tokens"}))
    usage.update(_clean_usage(raw_usage.get("completion_tokens_details"), {"reasoning_tokens": "reasoning_tokens"}))
    text = _text(message.get("content"))
    if not text and not calls:
        raise ProviderError("malformed provider response")
    return _ProviderReply(text, usage, calls, _text(choice.get("finish_reason")) or None)


# ---------------------------------------------------------------- mock
def _mock_structured(schema: dict[str, Any], seed_text: str) -> str:
    def build(node: Any) -> Any:
        if not isinstance(node, dict):
            return seed_text
        if "const" in node:
            return node["const"]
        if node.get("enum"):
            return node["enum"][0]
        kind = node.get("type")
        if kind == "object" or "properties" in node:
            return {k: build(v) for k, v in _as_dict(node.get("properties")).items()}
        if kind == "array":
            count = node.get("minItems", 0)
            count = min(count, 100) if isinstance(count, int) else 0
            return [build(node.get("items", {})) for _ in range(count)]
        if kind in {"integer", "number"}:
            return node.get("minimum", 0)
        if kind == "boolean":
            return True
        return seed_text
    return json.dumps(build(schema))


def _mock_reply(user_input: str, history: list[dict[str, Any]], tools: list[Tool],
                output_schema: dict[str, Any] | None, approved: set[str] | None) -> AgentResult:
    tool_events: list[dict[str, Any]] = []
    if tools:
        tool = tools[0]
        args = {"text": user_input} if tool.name == "echo" else \
            {"target": user_input} if tool.name == "demo_delete" else {}
        result, event = _execute_tool(tool.name, args, approved)
        tool_events.append(event)
        output = (f"Mock tool {tool.name} denied: approval required" if event["status"] == "denied"
                  else f"Mock tool {tool.name} result: {result}")
    else:
        turns = len(_normalize_history(history)) // 2
        output = f"Mock agent received: {user_input}" + (f" (remembered {turns} prior turns)" if turns else "")
    if output_schema:
        output = _mock_structured(output_schema, output)
    return AgentResult(output=output, provider="mock", model="mock", tool_events=tool_events,
                       usage={"input_tokens": len(user_input.split()),
                              "output_tokens": len(output.split())},
                       finish_reason="stop")


# ---------------------------------------------------------------- run / resume
_FINISH_REASONS = {"stop": "stop", "end_turn": "stop", "max_tokens": "length",
                   "length": "length", "tool_use": "tool_calls",
                   "tool_calls": "tool_calls", "function_call": "tool_calls"}


def _neutral_finish(reason: str | None) -> str | None:
    """One vocabulary for callers: stop / length / tool_calls / provider word."""
    if not reason:
        return None
    return _FINISH_REASONS.get(reason.lower(), reason.lower())


def run_agent(user_input: str, system: str, history: list[dict[str, Any]] | None = None,
              output_schema: dict[str, Any] | None = None, tools: list[str] | None = None,
              approved_tools: set[str] | None = None, deadline: float | None = None) -> AgentResult:
    """Neutral entry point. Returns AgentResult; raises typed ProviderError."""
    provider = _provider()
    selected = _selected_tools(tools)
    items = _normalize_history(history or []) + [{"type": "text", "role": "user", "content": user_input}]
    if provider == "mock":
        result = _mock_reply(user_input, history or [], selected, output_schema, approved_tools)
    else:
        deadline = deadline if deadline is not None else _deadline()
        usage: dict[str, int] = {}
        tool_events: list[dict[str, Any]] = []
        reply = _ProviderReply()
        max_rounds = _env_int("MAX_TOOL_ROUNDS", 4, 0, 8)
        for round_no in range(max_rounds + 1):
            reply = _call_provider(provider, system, items, selected, output_schema, deadline)
            for key, value in reply.usage.items():
                usage[key] = usage.get(key, 0) + value
            if not reply.tool_calls or round_no == max_rounds:
                if reply.tool_calls:
                    tool_events.append({"name": reply.tool_calls[0]["name"], "status": "error",
                                        "result": "tool round limit reached"})
                break
            for call in reply.tool_calls[:16]:  # cap executions per round
                if call["name"] not in {t.name for t in selected}:
                    # Provider named a tool the caller never offered: never run it.
                    result_text = "tool not selected" if call["name"] in TOOLS else "unknown tool"
                    event = {"name": call["name"], "args": call["args"],
                             "status": "error", "result": result_text}
                else:
                    result_text, event = _execute_tool(call["name"], call["args"], approved_tools)
                tool_events.append(event)
                items.append({"type": "tool_call", "id": call.get("id"),
                              "name": call["name"], "args": call["args"]})
                items.append({"type": "tool_result", "id": call.get("id"),
                              "name": call["name"], "content": result_text})
        result = AgentResult(output=reply.text, provider=provider, model=_model(provider),
                             usage=usage, tool_events=tool_events, finish_reason=_neutral_finish(reply.finish_reason))
    cap = _env_int("MAX_OUTPUT_CHARS", 64000, 100, 1000000)
    if len(result.output) > cap:
        result.output = result.output[:cap]
        result.warnings.append("output_truncated")
    if output_schema:
        try:
            parsed = json.loads(result.output)
        except json.JSONDecodeError as exc:
            raise StructuredOutputError("provider returned invalid structured output") from exc
        if not _validate_instance(parsed, output_schema):
            raise StructuredOutputError("provider returned invalid structured output")
        result.structured_output = parsed
    return result


def resume_agent(user_input: str, system: str, history: list[dict[str, Any]] | None = None,
                 approved_tools: set[str] | None = None, **kwargs: Any) -> AgentResult:
    """Resume after a human approved side-effecting tool(s) by name."""
    return run_agent(user_input, system, history, approved_tools=approved_tools, **kwargs)


# ---------------------------------------------------------------- streaming
def _event(text: str = "", usage: dict[str, int] | None = None, done: bool = False,
           type_: str = "text", tool_event: dict[str, Any] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"text": text, "done": done, "type": type_}
    if usage:
        result["usage"] = usage
    if tool_event:
        result["tool_event"] = tool_event
    return result


def _stream_payload(provider: str, system: str, items: list[dict[str, Any]],
                    tools: list[Tool], output_schema: dict[str, Any] | None,
                    deadline: float | None):
    model, max_tokens = _model(provider), _max_tokens()
    if provider == "gemini":
        payload: dict[str, Any] = {"systemInstruction": {"parts": [{"text": system}]},
                                   "contents": _provider_messages(items, provider),
                                   "generationConfig": {"maxOutputTokens": max_tokens}}
        if output_schema:
            payload["generationConfig"].update(responseMimeType="application/json",
                                               responseSchema=output_schema)
        if tools:
            payload["tools"] = _tool_declarations(provider, tools)
        url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
               f"{quote(model, safe='')}:streamGenerateContent?alt=sse")
        return _request(url, payload, {"x-goog-api-key": _require_env("GEMINI_API_KEY")}, deadline)
    if provider == "claude":
        payload = {"model": model, "max_tokens": max_tokens, "system": system, "stream": True,
                   "messages": _provider_messages(items, provider)}
        if output_schema:
            payload["output_config"] = {"format": {"type": "json_schema", "schema": output_schema}}
        if tools:
            payload["tools"] = _tool_declarations(provider, tools)
        return _request("https://api.anthropic.com/v1/messages", payload,
                        {"x-api-key": _require_env("ANTHROPIC_API_KEY"),
                         "anthropic-version": "2023-06-01"}, deadline)
    if provider == "ollama":
        payload = {"model": model, "stream": True,
                   "messages": [{"role": "system", "content": system}] + _provider_messages(items, provider),
                   "options": {"num_predict": max_tokens}}
        if output_schema:
            payload["format"] = output_schema
        if tools:
            payload["tools"] = _tool_declarations(provider, tools)
        headers = {"Authorization": f"Bearer {os.environ['OLLAMA_API_KEY']}"} if os.getenv("OLLAMA_API_KEY") else {}
        return _request(f"{_base_url('http://localhost:11434/api')}/chat", payload, headers, deadline)
    if provider != "openai_compatible":
        raise ValueError(f"Unsupported PROVIDER: {provider}")
    payload = {"model": model, "max_tokens": max_tokens, "stream": True,
               "stream_options": {"include_usage": True},
               "messages": [{"role": "system", "content": system}] + _provider_messages(items, provider)}
    if output_schema:
        payload["response_format"] = {"type": "json_schema", "json_schema": {
            "name": "agent_result", "schema": output_schema, "strict": True}}
    if tools:
        payload["tools"] = _tool_declarations(provider, tools)
    headers = {"Authorization": f"Bearer {os.environ['OPENAI_COMPATIBLE_API_KEY']}"} \
        if os.getenv("OPENAI_COMPATIBLE_API_KEY") else {}
    return _request(f"{_base_url('http://localhost:11434/v1')}/chat/completions", payload, headers, deadline)


def _parse_sse_lines(lines: Iterator[bytes], provider: str) -> Iterator[dict[str, Any]]:
    """Defensive SSE parsing: malformed lines become error events, never crashes,
    and thinking/refusal/tool content is never emitted as answer text."""
    done_seen = False
    for raw in lines:
        line = raw.decode("utf-8", "replace").strip() if isinstance(raw, (bytes, bytearray)) else str(raw).strip()
        if not line or not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            if not done_seen:
                done_seen = True
                yield _event(done=True)
            continue
        try:
            payload = json.loads(data)
        except json.JSONDecodeError:
            yield _event(type_="error")
            continue
        if not isinstance(payload, dict):
            yield _event(type_="error")
            continue
        if provider == "claude":
            yield from _claude_stream_events(payload)
        elif provider == "gemini":
            yield from _gemini_stream_events(payload)
        else:
            yield from _openai_stream_events(payload)


def _claude_stream_events(payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
    event_type = payload.get("type")
    if event_type == "content_block_delta":
        delta = _as_dict(payload.get("delta"))
        if delta.get("type") == "thinking_delta":
            yield _event(type_="thinking")
        elif delta.get("type") == "input_json_delta":
            yield _event(type_="tool_call", tool_event={"name": "", "status": "streaming",
                                                        "args_fragment": _text(delta.get("partial_json"))})
        elif _text(delta.get("text")):
            yield _event(_text(delta["text"]))
    elif event_type == "content_block_start":
        block = _as_dict(payload.get("content_block"))
        if block.get("type") == "tool_use":
            yield _event(type_="tool_call", tool_event={"name": _text(block.get("name")),
                                                        "status": "streaming", "id": _text(block.get("id"))})
        elif block.get("type") == "thinking":
            yield _event(type_="thinking")
    elif event_type == "message_start":
        usage = _clean_usage(_as_dict(payload.get("message")).get("usage"),
                             {"input_tokens": "input_tokens",
                              "cache_read_input_tokens": "cache_read_tokens",
                              "cache_creation_input_tokens": "cache_creation_tokens"})
        if usage:
            yield _event(usage=usage, type_="usage")
    elif event_type == "message_delta":
        if _as_dict(payload.get("delta")).get("stop_reason") == "refusal":
            yield _event(type_="refusal")
        usage = _clean_usage(payload.get("usage"), {"output_tokens": "output_tokens"})
        if usage:
            yield _event(usage=usage, type_="usage")
    elif event_type == "message_stop":
        yield _event(done=True)
    elif event_type == "error":
        yield _event(type_="error")


def _gemini_stream_events(payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
    if _as_dict(payload.get("promptFeedback")).get("blockReason"):
        yield _event(type_="refusal")
        return
    candidates = _as_list(payload.get("candidates"))
    candidate = _as_dict(candidates[0]) if candidates else {}
    for part in _as_list(_as_dict(candidate.get("content")).get("parts")):
        if not isinstance(part, dict):
            continue
        if part.get("thought"):
            yield _event(type_="thinking")
        elif isinstance(part.get("functionCall"), dict):
            call = part["functionCall"]
            yield _event(type_="tool_call", tool_event={"name": _text(call.get("name")),
                                                        "status": "streaming",
                                                        "args": _parse_tool_args(call.get("args"))})
        elif _text(part.get("text")):
            yield _event(_text(part["text"]))
    usage = _clean_usage(payload.get("usageMetadata"), {
        "promptTokenCount": "input_tokens", "candidatesTokenCount": "output_tokens",
        "thoughtsTokenCount": "reasoning_tokens", "cachedContentTokenCount": "cache_read_tokens"})
    if usage:
        yield _event(usage=usage, type_="usage")
    finish = _text(candidate.get("finishReason"))
    if finish in {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"}:
        yield _event(type_="refusal")
    elif finish:
        yield _event(done=True)


def _openai_stream_events(payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
    choices = _as_list(payload.get("choices"))
    choice = _as_dict(choices[0]) if choices else {}
    delta = _as_dict(choice.get("delta"))
    if delta.get("refusal"):
        yield _event(type_="refusal")
    if delta.get("reasoning_content") or delta.get("reasoning"):
        yield _event(type_="thinking")
    for call in _as_list(delta.get("tool_calls")):
        fn = _as_dict(_as_dict(call).get("function"))
        yield _event(type_="tool_call", tool_event={
            "name": _text(fn.get("name")), "status": "streaming",
            "id": _text(_as_dict(call).get("id")), "args_fragment": _text(fn.get("arguments"))})
    if _text(delta.get("content")):
        yield _event(_text(delta["content"]))
    raw_usage = _as_dict(payload.get("usage"))
    usage = _clean_usage(raw_usage, {"prompt_tokens": "input_tokens",
                                     "completion_tokens": "output_tokens",
                                     "input_tokens": "input_tokens", "output_tokens": "output_tokens"})
    usage.update(_clean_usage(raw_usage.get("completion_tokens_details"),
                              {"reasoning_tokens": "reasoning_tokens"}))
    if usage:
        yield _event(usage=usage, type_="usage")
    if choice.get("finish_reason") == "content_filter":
        yield _event(type_="refusal")
    elif choice.get("finish_reason"):
        yield _event(done=True)


def stream_agent(user_input: str, system: str, history: list[dict[str, Any]] | None = None,
                 output_schema: dict[str, Any] | None = None, tools: list[str] | None = None,
                 approved_tools: set[str] | None = None,
                 deadline: float | None = None) -> Iterator[dict[str, Any]]:
    """Yield neutral events: text / thinking / tool_call / refusal / usage / error.

    Tool execution loop runs on /run; streamed tool calls are surfaced as
    events (mock executes deterministically so tests can exercise the path).
    """
    provider = _provider()
    selected = _selected_tools(tools)
    items = _normalize_history(history or []) + [{"type": "text", "role": "user", "content": user_input}]
    cap = _env_int("MAX_OUTPUT_CHARS", 64000, 100, 1000000)
    emitted = 0

    def capped(events: Iterator[dict[str, Any]]) -> Iterator[dict[str, Any]]:
        nonlocal emitted
        for event in events:
            if deadline is not None and time.monotonic() > deadline:
                raise ProviderError("total deadline exceeded")
            text = event.get("text", "")
            if text:
                if emitted >= cap:
                    if not (event.get("done") or event.get("usage")):
                        continue
                    event = {**event, "text": ""}  # keep done/usage, drop text
                else:
                    event = {**event, "text": text[:cap - emitted]}
                    emitted += len(event["text"])
            yield event

    if provider == "mock":
        result = _mock_reply(user_input, history or [], selected, output_schema, approved_tools)
        for tool_event in result.tool_events:
            yield _event(type_="tool_call", tool_event=tool_event)
        words = result.output.split(" ")
        yield from capped(_event(word + (" " if i < len(words) - 1 else ""))
                          for i, word in enumerate(words))
        yield _event(done=True, usage=result.usage)
        return
    deadline = deadline if deadline is not None else _deadline()
    with _stream_payload(provider, system, items, selected, output_schema, deadline) as response:
        if provider == "ollama":
            def ollama_events() -> Iterator[dict[str, Any]]:
                for raw in response:
                    if deadline is not None and time.monotonic() > deadline:
                        raise ProviderError("total deadline exceeded")
                    if not raw.strip():
                        continue
                    try:
                        data = json.loads(raw)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        yield _event(type_="error")
                        continue
                    if not isinstance(data, dict):
                        yield _event(type_="error")
                        continue
                    message = _as_dict(data.get("message"))
                    if message.get("thinking"):
                        yield _event(type_="thinking")
                    for call in _as_list(message.get("tool_calls")):
                        fn = _as_dict(_as_dict(call).get("function"))
                        yield _event(type_="tool_call", tool_event={
                            "name": _text(fn.get("name")), "status": "streaming",
                            "args": _parse_tool_args(fn.get("arguments"))})
                    usage = _clean_usage(data, {"prompt_eval_count": "input_tokens",
                                                "eval_count": "output_tokens"}) if data.get("done") else None
                    yield _event(_text(message.get("content")), usage, bool(data.get("done")))
            yield from capped(ollama_events())
        else:
            yield from capped(_parse_sse_lines(response, provider))


# ---------------------------------------------------------------- auth
@dataclass
class AuthContext:
    tenant: str
    subject: str = "default"


def _client_ip(request: FastAPIRequest) -> str:
    return request.client.host if request.client else "unknown"


def _subject(request: FastAPIRequest) -> str:
    subject = (request.headers.get("X-User-ID") or "default").strip()
    if len(subject) > 128 or any(ord(c) < 32 for c in subject):
        raise HTTPException(status_code=422, detail="invalid X-User-ID")
    return subject or "default"


def _authenticate(request: FastAPIRequest, rate_limit: bool = True) -> AuthContext:
    """Fail closed: real provider or REQUIRE_API_KEY with no keys -> 503.
    Only mock with no keys configured stays open (local demo)."""
    try:
        keys = _api_keys()
        required = _env_bool("REQUIRE_API_KEY")
        provider = _provider()
    except ConfigError as exc:
        raise HTTPException(status_code=503, detail="service misconfigured") from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="service misconfigured") from exc
    if (required or provider != "mock") and not keys:
        raise HTTPException(status_code=503, detail="service misconfigured")
    api_key = request.headers.get("X-API-Key")
    tenant: str
    if not keys and not required:  # mock local demo
        tenant = os.getenv("DEFAULT_TENANT_ID", "local")
    else:
        ip = _client_ip(request)
        try:
            if failed_auth_limiter.peek_exceeded(f"authfail:{ip}"):
                raise HTTPException(status_code=429, detail="too many failed attempts",
                                    headers={"Retry-After": "60"})
        except DependencyError as exc:
            raise HTTPException(status_code=503, detail="service unavailable") from exc

        def fail(status: int, detail: str) -> HTTPException:
            try:
                failed_auth_limiter.record(f"authfail:{ip}")
            except DependencyError:
                pass
            return HTTPException(status_code=status, detail=detail)

        if not api_key:
            raise fail(401, "X-API-Key is required")
        presented = hashlib.sha256(api_key.encode()).hexdigest()
        matched: str | None = None
        for candidate, expected in keys.items():  # full scan, constant-time compares
            if hmac.compare_digest(presented, expected):
                matched = candidate
        if matched is None:
            raise fail(401, "invalid API key")
        tenant = matched
        requested = request.headers.get("X-Tenant-ID")
        if requested and not hmac.compare_digest(requested, tenant):
            raise HTTPException(status_code=403, detail="tenant does not match API key")
    subject = _subject(request)
    if rate_limit:
        try:
            # Tenant+IP bucket first: rotating the caller-supplied X-User-ID
            # must not reset the limit. Subject bucket is additional.
            allowed, retry_after = rate_limiter.allow(f"{tenant}:{_client_ip(request)}")
            if allowed:
                allowed, retry_after = rate_limiter.allow(
                    f"{tenant}:{subject}:{_client_ip(request)}")
        except DependencyError as exc:
            raise HTTPException(status_code=503, detail="service unavailable") from exc
        if not allowed:
            raise HTTPException(status_code=429, detail="rate limit exceeded",
                                headers={"Retry-After": str(retry_after)})
    return AuthContext(tenant, subject)


def authenticate(request: FastAPIRequest) -> str:
    return _authenticate(request).tenant


# ---------------------------------------------------------------- endpoints
class RunRequest(BaseModel):
    input: str = Field(max_length=32000)
    # Caller-controlled (see module docstring): never put secrets here.
    system: str = Field(default="You are a concise, helpful agent.", max_length=8000)
    conversation_id: str | None = Field(default=None, max_length=128)
    reset: bool = False
    output_schema: dict[str, Any] | None = None
    tools: list[str] | None = Field(default=None, max_length=16)


@app.middleware("http")
async def _security_headers(request: FastAPIRequest, call_next):  # noqa: ANN001, ANN202
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > 262144:
        return Response(content='{"detail":"request too large"}', status_code=413,
                        media_type="application/json")
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    return response


def _record_request(endpoint: str, started: float, status: str = "success",
                    error: Exception | None = None) -> None:
    try:
        provider = _provider()
    except ValueError:
        provider = "unknown"
    REQUESTS.labels(endpoint, provider, status).inc()
    LATENCY.labels(endpoint, provider).observe(time.perf_counter() - started)
    if error:
        ERRORS.labels(endpoint, provider, type(error).__name__).inc()


_SCHEMA_TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}


def _check_schema(node: Any, depth: int = 0) -> bool:
    """Minimal JSON-Schema sanity: known type names, bounded nesting."""
    if depth > 12 or not isinstance(node, dict):
        return depth <= 12 and isinstance(node, bool)
    declared = node.get("type")
    if declared is not None:
        names = declared if isinstance(declared, list) else [declared]
        if not names or any(name not in _SCHEMA_TYPES for name in names):
            return False
    required = node.get("required")
    if required is not None and not (isinstance(required, list)
                                     and all(isinstance(k, str) for k in required)):
        return False
    for keyword in ("minLength", "maxLength", "minItems", "maxItems"):
        bound = node.get(keyword)
        if bound is not None and not (isinstance(bound, int) and not isinstance(bound, bool)
                                      and 0 <= bound <= 100000):
            return False
    pattern = node.get("pattern")
    if pattern is not None:
        if not isinstance(pattern, str) or len(pattern) > 200:
            return False
        try:
            re.compile(pattern)
        except re.error:
            return False
    if "enum" in node and not isinstance(node["enum"], list):
        return False
    for keyword in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
        bound = node.get(keyword)
        if bound is not None and not (isinstance(bound, (int, float))
                                      and not isinstance(bound, bool)):
            return False
    for key in ("properties", "patternProperties", "$defs", "definitions"):
        subs = node.get(key)
        if isinstance(subs, dict) and not all(_check_schema(v, depth + 1) for v in subs.values()):
            return False
    for key in ("items", "additionalProperties", "contains", "not"):
        if key in node and not _check_schema(node[key], depth + 1):
            return False
    for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
        subs = node.get(key)
        if subs is not None and not (isinstance(subs, list)
                                     and all(_check_schema(v, depth + 1) for v in subs)):
            return False
    return True


def _validate_payload(payload: RunRequest) -> None:
    if payload.output_schema is not None:
        if len(json.dumps(payload.output_schema)) > 16000:
            raise HTTPException(status_code=422, detail="output_schema too large")
        if not _check_schema(payload.output_schema):
            raise HTTPException(status_code=422, detail="output_schema is not a valid JSON Schema")
    try:
        _selected_tools(payload.tools)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="unknown tool") from exc


def _history_or_503(auth: AuthContext, payload: RunRequest) -> list[dict[str, Any]]:
    if payload.reset:
        return []  # old history is only replaced after a successful run
    try:
        return store.get(auth.tenant, payload.conversation_id, auth.subject)
    except DependencyError as exc:
        raise HTTPException(status_code=503, detail="service unavailable") from exc


def _persist(auth: AuthContext, payload: RunRequest, output: str) -> str | None:
    try:
        store.append(auth.tenant, payload.conversation_id, payload.input, output,
                     subject=auth.subject, replace=payload.reset)
        return None
    except DependencyError:
        return "persistence_failed"  # answer still returns; caller is warned


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics")
def metrics(request: FastAPIRequest) -> Response:
    try:
        required = _env_bool("REQUIRE_API_KEY")
        keys = _api_keys()
        provider = _provider()
    except (ConfigError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="service misconfigured") from exc
    if required or keys or provider != "mock":
        _authenticate(request, rate_limit=False)
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id: str, request: FastAPIRequest) -> dict[str, Any]:
    auth = _authenticate(request)
    if len(conversation_id) > 128:
        raise HTTPException(status_code=422, detail="invalid conversation_id")
    try:
        store.clear(auth.tenant, conversation_id, auth.subject)
    except DependencyError as exc:
        raise HTTPException(status_code=503, detail="service unavailable") from exc
    return {"deleted": True, "conversation_id": conversation_id}


@app.post("/run")
def run(request: FastAPIRequest, payload: RunRequest) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        auth = _authenticate(request)
        _validate_payload(payload)
        history = _history_or_503(auth, payload)
    except HTTPException as exc:
        _record_request("run", started, "error", exc)
        raise
    semaphore = _concurrency()
    if not semaphore.acquire(timeout=5):
        _record_request("run", started, "error")
        raise HTTPException(status_code=503, detail="service busy", headers={"Retry-After": "5"})
    try:
        result = run_agent(payload.input, payload.system, history,
                           output_schema=payload.output_schema, tools=payload.tools)
    except ProviderRateLimit as exc:
        _record_request("run", started, "error", exc)
        raise HTTPException(status_code=429, detail="provider rate limited",
                            headers={"Retry-After": str(exc.retry_after)}) from exc
    except ConfigError as exc:
        _record_request("run", started, "error", exc)
        raise HTTPException(status_code=503, detail="service misconfigured") from exc
    except (ProviderError, ValueError) as exc:
        _record_request("run", started, "error", exc)
        logger.warning("provider error trace=%s type=%s", uuid.uuid4().hex, type(exc).__name__)
        raise HTTPException(status_code=502, detail="provider error") from exc
    finally:
        semaphore.release()
    warning = _persist(auth, payload, result.output)
    if warning:
        result.warnings.append(warning)
    _record_usage(result.provider, result.usage)
    _record_request("run", started)
    logger.info("run ok trace=%s tenant=%s provider=%s", result.trace_id, auth.tenant, result.provider)
    return {"output": result.output, "conversation_id": payload.conversation_id or "",
            "tenant_id": auth.tenant, "usage": result.usage, "tool_events": result.tool_events,
            "warnings": result.warnings, "trace_id": result.trace_id,
            "structured_output": result.structured_output}


@app.post("/stream")
def stream(request: FastAPIRequest, payload: RunRequest) -> StreamingResponse:
    auth = _authenticate(request)
    _validate_payload(payload)
    history = _history_or_503(auth, payload)
    trace_id = uuid.uuid4().hex

    def body() -> Iterator[str]:
        started = time.perf_counter()
        parts: list[str] = []
        usage: dict[str, int] = {}
        semaphore = _concurrency()
        if not semaphore.acquire(timeout=5):
            yield "\n[stream error]"
            return
        try:
            for event in stream_agent(payload.input, payload.system, history,
                                      output_schema=payload.output_schema, tools=payload.tools):
                if event.get("type") in {"error", "refusal"}:
                    raise ProviderError("provider stream error")
                if event.get("usage"):
                    usage.update(event["usage"])  # aggregate; recorded once below
                text = event.get("text", "")
                if text:
                    parts.append(text)
                    yield text
            output = "".join(parts)
            if payload.output_schema:
                parsed = json.loads(output)
                if not _validate_instance(parsed, payload.output_schema):
                    raise StructuredOutputError("streamed output failed schema validation")
            _persist(auth, payload, output)
            _record_usage(_provider(), usage)
            _record_request("stream", started)
            logger.info("stream ok trace=%s tenant=%s", trace_id, auth.tenant)
        except ProviderRateLimit as exc:
            _record_request("stream", started, "error", exc)
            yield "\n[stream error]"
        except Exception as exc:  # fixed marker only; details never reach client
            _record_request("stream", started, "error", exc)
            yield "\n[stream error]"
        finally:
            semaphore.release()

    return StreamingResponse(body(), media_type="text/plain; charset=utf-8",
                             headers={"X-Trace-ID": trace_id})


try:
    validate_config()
except (ConfigError, ValueError) as exc:
    raise RuntimeError(f"invalid configuration: {exc}") from exc
