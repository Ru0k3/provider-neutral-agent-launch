"""The /run contract: response shape, input caps, errors, schema, tools.

Mock mode is the deterministic path, so contract shape is asserted there;
provider-backed paths assert the same shape through faked transport.
"""

import json
from unittest.mock import patch

import pytest
from conftest import FakeResponse


def test_run_response_full_payload(client, conversation_id):
    response = client.post(
        "/run",
        json={"input": "hello world", "system": "Be concise.", "conversation_id": conversation_id},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["output"] == "Mock agent received: hello world"
    assert body["conversation_id"] == conversation_id
    assert isinstance(body["usage"], dict)
    assert body["usage"]["input_tokens"] > 0
    assert body["usage"]["output_tokens"] > 0
    assert isinstance(body["tool_events"], list)
    assert isinstance(body["warnings"], list)
    assert isinstance(body["trace_id"], str) and body["trace_id"]


def test_run_without_conversation_id_still_returns_one(client):
    body = client.post("/run", json={"input": "hello"}).json()
    assert body["output"] == "Mock agent received: hello"
    assert "conversation_id" in body


def test_trace_ids_differ_per_request(client):
    first = client.post("/run", json={"input": "one"}).json()
    second = client.post("/run", json={"input": "two"}).json()
    assert first["trace_id"] != second["trace_id"]


@pytest.mark.parametrize(
    "payload",
    [
        {"input": "x" * 32001},
        {"input": "hello", "system": "x" * 8001},
        {},
        {"input": 123},
        {"input": "hello", "conversation_id": "x" * 129},
    ],
)
def test_run_rejects_oversized_or_malformed_input(client, payload):
    assert client.post("/run", json=payload).status_code == 422


def test_run_accepts_input_at_the_cap(client):
    response = client.post("/run", json={"input": "x" * 32000})
    assert response.status_code == 200


def test_provider_failure_is_generic_502_without_leaks(client, app_mod, monkeypatch, configure_auth):
    keys = configure_auth()
    monkeypatch.setenv("PROVIDER", "claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    secret_detail = "internal-detail-that-must-not-leak"
    with patch.object(app_mod, "urlopen", side_effect=OSError(secret_detail)):
        response = client.post("/run", headers={"X-API-Key": keys["tenant-a"]}, json={"input": "hello"})
    assert response.status_code == 502
    assert secret_detail not in response.text
    assert "test-key" not in response.text


@pytest.mark.parametrize(
    "provider,env,payload",
    [
        ("gemini", {"GEMINI_API_KEY": "k"}, {}),
        ("gemini", {"GEMINI_API_KEY": "k"}, {"candidates": []}),
        ("claude", {"ANTHROPIC_API_KEY": "k"}, {"content": "not-a-list"}),
        ("claude", {"ANTHROPIC_API_KEY": "k"}, {}),
        ("ollama", {}, {}),
        ("ollama", {}, {"message": {}}),
        ("openai_compatible", {}, {"choices": []}),
        ("openai_compatible", {}, {"choices": [{"message": {}}]}),
    ],
)
def test_malformed_provider_payload_is_502_not_crash(
    client, app_mod, monkeypatch, configure_auth, provider, env, payload
):
    keys = configure_auth()
    monkeypatch.setenv("PROVIDER", provider)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    with patch.object(app_mod, "urlopen", return_value=FakeResponse(payload)):
        response = client.post("/run", headers={"X-API-Key": keys["tenant-a"]}, json={"input": "hello"})
    assert response.status_code == 502, response.text
    assert "Traceback" not in response.text


def test_non_json_provider_payload_is_502(client, app_mod, monkeypatch, configure_auth):
    keys = configure_auth()
    monkeypatch.setenv("PROVIDER", "ollama")
    with patch.object(app_mod, "urlopen", return_value=FakeResponse(b"<html>gateway error</html>")):
        response = client.post("/run", headers={"X-API-Key": keys["tenant-a"]}, json={"input": "hello"})
    assert response.status_code == 502


OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}


def test_output_schema_mock_path_returns_structured_answer(client):
    response = client.post(
        "/run",
        json={"input": "Say hello", "output_schema": OUTPUT_SCHEMA},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    structured = body.get("structured_output")
    if structured is None:
        structured = json.loads(body["output"])
    assert isinstance(structured, dict)
    assert isinstance(structured["answer"], str) and structured["answer"]


def test_invalid_output_schema_is_rejected_not_500(client):
    response = client.post(
        "/run",
        json={"input": "hello", "output_schema": {"type": "not-a-real-type"}},
    )
    assert response.status_code in {400, 422}


def test_tool_registry_mock_path_reports_tool_events(client):
    # Tools are selected by registry name; the mock executes deterministically.
    response = client.post("/run", json={"input": "hello tool", "tools": ["echo"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tool_events"], "echo tool should produce a tool event"
    assert body["tool_events"][0]["name"] == "echo"
    assert "hello tool" in body["output"]


def test_side_effecting_tool_is_denied_without_approval(client):
    response = client.post("/run", json={"input": "thing", "tools": ["demo_delete"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tool_events"][0]["status"] == "denied"


def test_unknown_tool_name_is_rejected_not_500(client):
    response = client.post("/run", json={"input": "hello", "tools": ["no-such-tool"]})
    assert response.status_code in {400, 422}


def test_delete_conversation_clears_history(client, conversation_id):
    first = client.post("/run", json={"input": "first", "conversation_id": conversation_id})
    assert first.status_code == 200
    deleted = client.delete(f"/conversations/{conversation_id}")
    assert deleted.status_code in {200, 204}
    after = client.post("/run", json={"input": "second", "conversation_id": conversation_id})
    assert "remembered" not in after.json()["output"]


def test_delete_unknown_conversation_is_not_a_server_error(client, conversation_id):
    response = client.delete(f"/conversations/{conversation_id}")
    assert response.status_code in {200, 204, 404}


def test_per_user_isolation_with_x_user_id(client, conversation_id):
    alice = {"X-User-ID": "alice"}
    bob = {"X-User-ID": "bob"}
    client.post("/run", headers=alice, json={"input": "alice first", "conversation_id": conversation_id})
    bob_turn = client.post("/run", headers=bob, json={"input": "bob first", "conversation_id": conversation_id})
    assert "remembered" not in bob_turn.json()["output"], "bob must not see alice's history"
    alice_turn = client.post("/run", headers=alice, json={"input": "alice second", "conversation_id": conversation_id})
    assert "remembered 1 prior turns" in alice_turn.json()["output"]


def test_delete_only_clears_own_users_conversation(client, conversation_id):
    alice = {"X-User-ID": "alice"}
    bob = {"X-User-ID": "bob"}
    client.post("/run", headers=alice, json={"input": "alice first", "conversation_id": conversation_id})
    client.post("/run", headers=bob, json={"input": "bob first", "conversation_id": conversation_id})
    assert client.delete(f"/conversations/{conversation_id}", headers=alice).status_code in {200, 204}
    bob_turn = client.post("/run", headers=bob, json={"input": "bob second", "conversation_id": conversation_id})
    assert "remembered 1 prior turns" in bob_turn.json()["output"]
