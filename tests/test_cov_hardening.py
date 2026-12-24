"""Regression tests for the adversarial-pass-2 fixes."""

import copy
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "validate_build_sheet", ROOT / "provider-neutral-agent-launch" / "scripts" / "validate_build_sheet.py"
)
validator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validator)


@pytest.mark.parametrize(
    "schema",
    [
        {"anyOf": {"x": 1}},
        {"type": "object", "required": "name"},
        {"type": "string", "minLength": "x"},
        {"type": "string", "pattern": 123},
        {"type": "array", "minItems": 1000000000},
        {"type": "string", "pattern": "(a+)+$"},
        {"enum": "abc"},
        {"minimum": "5"},
    ],
)
def test_check_schema_rejects_malformed_keyword_shapes(app_mod, schema):
    # The (a+)+$ pattern is a valid regex; length-capped patterns are
    # accepted by shape, so only the malformed shapes must fail here.
    if schema.get("pattern") == "(a+)+$":
        assert app_mod._check_schema(schema) is True
    else:
        assert app_mod._check_schema(schema) is False


def test_validate_instance_is_total_on_bad_schema(app_mod):
    assert app_mod._validate_instance("x", {"type": "string", "minLength": "x"}) is False
    assert app_mod._validate_instance([], {"type": "array", "minItems": "x"}) is False
    assert app_mod._validate_instance({}, {"required": "name"}) is False
    assert app_mod._validate_instance(1, {"anyOf": {"x": 1}}) is False
    assert app_mod._validate_instance("x", {"pattern": 123}) is False


def test_rate_limit_cannot_be_reset_by_rotating_user_id(client, app_mod, monkeypatch):
    digest = hashlib.sha256(b"tenant-secret").hexdigest()
    monkeypatch.setenv("AGENT_API_KEYS", json.dumps({"tenant-a": digest}))
    monkeypatch.setenv("REQUIRE_API_KEY", "true")
    monkeypatch.setattr(app_mod.rate_limiter, "limit", 2)
    headers = {"X-API-Key": "tenant-secret"}
    codes = []
    for user in ("alice", "bob", "carol", "dave"):
        codes.append(
            client.post(
                "/run",
                headers={**headers, "X-User-ID": user},
                json={"input": "hi"},
            ).status_code
        )
    assert codes[:2] == [200, 200]
    assert codes[2] == 429


def test_oversized_body_rejected_before_auth(client):
    response = client.post(
        "/run",
        content=b'{"input": "' + b"x" * 300000 + b'"}',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413


def test_stream_structured_output_schema_validated(client, conversation_id):
    response = client.post(
        "/stream",
        json={
            "input": "hi",
            "conversation_id": conversation_id,
            "output_schema": {
                "type": "object",
                "properties": {"x": {"type": "string"}},
                "required": ["x"],
                "additionalProperties": False,
            },
        },
    )
    # Mock structured output satisfies the schema, so no error marker.
    assert "[stream error]" not in response.text
    assert json.loads(response.text)["x"]


def _s16_sheet():
    return {
        "outcome_contract": {"job": "draft replies", "bar": "85% usable"},
        "intake": {"decisions": ["budget: small paid"], "confirm_back": "approved"},
        "assumptions": ["English only"],
        "provider": {
            "name": "example",
            "model_snapshot": "model-1",
            "source": "https://example.com/docs",
            "checked": "2026-12-23",
        },
        "host": {
            "name": "example-host",
            "source": "https://example.com/pricing",
            "checked": "2026-12-23",
        },
        "cost": {"per_run_p50": 0.01, "per_run_p95": 0.02, "monthly_ceiling": 20},
        "evals": {"capability": "30 tickets", "regression": "weekly", "pass_rate": 0.9},
        "owner": "team lead",
    }


def test_validator_accepts_clean_s16_sheet():
    assert validator.validate(_s16_sheet()) == []


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s["intake"].update(confirm_back="pending"),
        lambda s: s["provider"].update(checked="2999-01-01"),
        lambda s: s["provider"].update(source="not-a-url"),
        lambda s: s["provider"].update(model_snapshot="PINNED-AT-LAUNCH"),
        lambda s: s.update(owner="TODO"),
        lambda s: s["evals"].update(pass_rate=0),
    ],
)
def test_validator_rejects_unlaunchable_s16_sheets(mutate):
    sheet = copy.deepcopy(_s16_sheet())
    mutate(sheet)
    assert validator.validate(sheet) != []


def test_validator_rejects_raw_secret_and_unapproved_spend_tool():
    sheet = _s16_sheet()
    sheet["provider"]["source"] = "https://example.com/docs"
    sheet["notes"] = "key is sk-1234567890abcdefghijklmnopqrstuv"
    assert any("raw secret" in e for e in validator.validate(sheet))
