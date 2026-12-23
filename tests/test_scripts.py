"""Helper scripts: key hashing, offline contract checks, benchmark config.

Scripts are exercised the way a user runs them (subprocess for the CLI
tools, import for the benchmark's pure helpers) with no network access.
"""

import hashlib
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_script(*args, stdin=""):
    return subprocess.run(
        [sys.executable, *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
        cwd=ROOT,
        check=False,
    )


def test_hash_api_key_prints_sha256():
    # Key goes via stdin, never argv (visible in ps/history).
    result = run_script("scripts/hash_api_key.py", stdin="my-secret-key\n")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == hashlib.sha256(b"my-secret-key").hexdigest()
    assert "my-secret-key" not in result.stdout


def test_hash_api_key_requires_input():
    result = run_script("scripts/hash_api_key.py", stdin="")
    assert result.returncode != 0


def test_verify_provider_contracts_passes_offline():
    result = run_script("scripts/verify_provider_contracts.py")
    assert result.returncode == 0, result.stdout + result.stderr


def load_module(name, relative_path):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve their module by name
    spec.loader.exec_module(module)
    return module


def test_contract_payloads_carry_schema_and_tool():
    contracts = load_module("verify_provider_contracts", "scripts/verify_provider_contracts.py")
    for builder in (
        contracts.claude_payload,
        contracts.gemini_payload,
        contracts.ollama_payload,
        contracts.openai_compatible_payload,
    ):
        payload = builder()
        assert isinstance(payload, dict) and payload
        text = str(payload)
        assert "get_weather" in text
        assert "answer" in text


def test_benchmark_configured_gating(monkeypatch):
    benchmark = load_module("benchmark_providers", "scripts/benchmark_providers.py")
    assert benchmark.configured("mock") is True
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("BASE_URL", raising=False)
    monkeypatch.delenv("OLLAMA_BENCHMARK", raising=False)
    assert benchmark.configured("gemini") is False
    assert benchmark.configured("claude") is False
    assert benchmark.configured("nonsense") is False
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    assert benchmark.configured("gemini") is True


def test_benchmark_mock_run_once(monkeypatch):
    benchmark = load_module("benchmark_providers", "scripts/benchmark_providers.py")
    monkeypatch.setenv("PROVIDER", "mock")
    result = benchmark.run_once("mock", "hello benchmark", 1)
    assert result.status == "ok"
    assert result.output_chars > 0
    assert result.total_latency_ms is not None and result.total_latency_ms >= 0
