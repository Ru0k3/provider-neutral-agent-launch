#!/usr/bin/env python3
"""Benchmark streaming latency and usage across configured providers.

Live requests go only to providers configured through environment variables.
Errors are sanitized to a type name; secret values are never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "examples" / "render-agent"))

import app  # noqa: E402

KNOWN_PROVIDERS = {"mock", "claude", "gemini", "ollama", "openai_compatible"}
MAX_ITERATIONS = 20


@dataclass
class Result:
    provider: str
    iteration: int
    status: str
    time_to_first_token_ms: float | None = None
    total_latency_ms: float | None = None
    output_chars: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    error: str | None = None


def env_bool(name: str) -> bool:
    """Proper boolean parse: 'false'/'0'/'no'/'off' are False, not truthy."""
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def configured(provider: str) -> bool:
    if provider == "mock":
        return True
    if provider == "gemini":
        return bool(os.getenv("GEMINI_API_KEY"))
    if provider == "claude":
        return bool(os.getenv("ANTHROPIC_API_KEY"))
    if provider == "ollama":
        return env_bool("OLLAMA_BENCHMARK") or bool(os.getenv("BASE_URL"))
    if provider == "openai_compatible":
        return bool(os.getenv("BASE_URL"))
    return False


def run_once(provider: str, prompt: str, iteration: int) -> Result:
    previous = os.environ.get("PROVIDER")
    os.environ["PROVIDER"] = provider
    started = time.perf_counter()
    first: float | None = None
    text_parts: list[str] = []
    usage: dict[str, int] = {}
    try:
        for event in app.stream_agent(prompt, "Answer concisely for a latency benchmark."):
            if event.get("type") in {"error", "refusal"}:
                raise app.ProviderError("provider stream error")
            text = event.get("text", "")
            if text and first is None:
                first = time.perf_counter()
            text_parts.append(text)
            usage.update({k: v for k, v in (event.get("usage") or {}).items() if v is not None})
        ended = time.perf_counter()
        return Result(
            provider=provider, iteration=iteration, status="ok",
            time_to_first_token_ms=round((first - started) * 1000, 2) if first else None,
            total_latency_ms=round((ended - started) * 1000, 2),
            output_chars=len("".join(text_parts)),
            input_tokens=usage.get("input_tokens", usage.get("prompt_tokens")),
            output_tokens=usage.get("output_tokens", usage.get("completion_tokens")),
        )
    except Exception as exc:  # report and continue; never leak provider detail
        ended = time.perf_counter()
        return Result(provider, iteration, "error", None,
                      round((ended - started) * 1000, 2),
                      error=f"provider error ({type(exc).__name__})")
    finally:
        if previous is None:
            os.environ.pop("PROVIDER", None)
        else:
            os.environ["PROVIDER"] = previous


def iterations(value: str) -> int:
    count = int(value)
    if not 1 <= count <= MAX_ITERATIONS:
        raise argparse.ArgumentTypeError(f"iterations must be 1..{MAX_ITERATIONS}")
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--providers", default="claude,gemini,ollama,openai_compatible",
                        help="Comma-separated providers (duplicates ignored)")
    parser.add_argument("--iterations", type=iterations, default=1)
    parser.add_argument("--prompt", default="Give one sentence explaining why tests matter.")
    parser.add_argument("--output", help="Optional JSON output path")
    args = parser.parse_args()
    if len(args.prompt) > 32000:
        parser.error("prompt too long")

    providers = list(dict.fromkeys(p.strip() for p in args.providers.split(",") if p.strip()))
    unknown = [p for p in providers if p not in KNOWN_PROVIDERS]
    if unknown:
        parser.error(f"unknown provider(s): {', '.join(unknown)}")

    results: list[Result] = []
    for provider in providers:
        if not configured(provider):
            results.append(Result(provider, 0, "skipped",
                                  error="provider credentials or endpoint not configured"))
            continue
        for iteration in range(1, args.iterations + 1):
            results.append(run_once(provider, args.prompt, iteration))

    output = json.dumps([asdict(r) for r in results], indent=2)
    print(output)
    if args.output:
        Path(args.output).write_text(output + "\n", encoding="utf-8")
    return 0 if all(r.status in {"ok", "skipped"} for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
