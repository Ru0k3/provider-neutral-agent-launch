"""Conversation memory bounds and Prometheus metric values.

Metrics are asserted by value (counter deltas), not by substring, so a
metric that exists but never moves still fails.
"""

import re


def metric_value(text, name, **labels):
    """Sum a Prometheus counter's samples matching the given labels."""
    total = 0.0
    found = False
    for line in text.splitlines():
        if line.startswith("#") or not line.startswith(name):
            continue
        match = re.match(rf"{re.escape(name)}(?:\{{([^}}]*)\}})?\s+([0-9.eE+-]+)$", line)
        if not match:
            continue
        sample_labels = dict(re.findall(r'(\w+)="([^"]*)"', match.group(1) or ""))
        if all(sample_labels.get(key) == value for key, value in labels.items()):
            total += float(match.group(2))
            found = True
    return total if found else None


def test_run_persists_and_reuses_conversation_history(client, conversation_id):
    first = client.post("/run", json={"input": "first", "conversation_id": conversation_id})
    second = client.post("/run", json={"input": "second", "conversation_id": conversation_id})
    third = client.post("/run", json={"input": "third", "conversation_id": conversation_id})
    assert first.status_code == second.status_code == third.status_code == 200
    assert "remembered" not in first.json()["output"]
    assert "remembered 1 prior turns" in second.json()["output"]
    assert "remembered 2 prior turns" in third.json()["output"]


def test_reset_clears_conversation_history(client, conversation_id):
    client.post("/run", json={"input": "first", "conversation_id": conversation_id})
    reset = client.post(
        "/run",
        json={"input": "new conversation", "conversation_id": conversation_id, "reset": True},
    )
    assert "remembered" not in reset.json()["output"]


def test_no_conversation_id_means_no_memory(client):
    client.post("/run", json={"input": "first"})
    second = client.post("/run", json={"input": "second"})
    assert "remembered" not in second.json()["output"]


def test_turn_cap_bounds_stored_history(app_mod, conversation_id):
    store = app_mod.store
    store.max_turns = 2
    for i in range(6):
        store.append("local", conversation_id, f"user {i}", f"assistant {i}")
    history = store.get("local", conversation_id)
    assert len(history) == 4, "history must be capped at max_turns user+assistant pairs"
    assert (history[-1]["role"], history[-1]["content"]) == ("assistant", "assistant 5")
    assert (history[0]["role"], history[0]["content"]) == ("user", "user 4")


def test_store_ttl_is_configured_and_positive(app_mod):
    assert isinstance(app_mod.store.ttl, int)
    assert 0 < app_mod.store.ttl <= 7 * 24 * 3600


def test_stream_persists_history(client, conversation_id):
    first = client.post("/stream", json={"input": "first", "conversation_id": conversation_id})
    second = client.post("/stream", json={"input": "second", "conversation_id": conversation_id})
    assert first.status_code == second.status_code == 200
    assert "remembered 1 prior turns" in second.text


def test_metrics_count_requests_by_value(client):
    before = client.get("/metrics").text
    before_count = metric_value(before, "agent_requests_total", endpoint="run", status="success") or 0

    client.post("/run", json={"input": "one"})
    client.post("/run", json={"input": "two"})

    after = client.get("/metrics").text
    after_count = metric_value(after, "agent_requests_total", endpoint="run", status="success")
    assert after_count is not None
    assert after_count - before_count == 2
    # Latency histogram and token counters are exposed with real samples.
    assert metric_value(after, "agent_request_latency_seconds_count", endpoint="run") is not None
    assert metric_value(after, "agent_tokens_total", direction="output_tokens") is not None


def test_metrics_count_errors_by_value(client, monkeypatch):
    before = client.get("/metrics").text
    before_errors = metric_value(before, "agent_errors_total", endpoint="run") or 0
    monkeypatch.setenv("PROVIDER", "unknown-provider")
    response = client.post("/run", json={"input": "hello"})
    # Unknown provider is a configuration error: fail closed with 503,
    # and /metrics fails closed too while the config is bogus.
    assert response.status_code == 503
    assert client.get("/metrics").status_code == 503
    monkeypatch.setenv("PROVIDER", "mock")
    after = client.get("/metrics").text
    after_errors = metric_value(after, "agent_errors_total", endpoint="run")
    assert after_errors is not None and after_errors - before_errors == 1
