# Load test result — <date> <profile>

Copy this file per run (for example `results-2026-12-23-capacity.md`) and
fill in every field. A result without the image digest and caps is not
comparable to the next run.

## Setup

- Image digest:
- Provider / model:
- Region / host plan:
- Redis tier (or none / in-memory):
- App instances (min/max, concurrency per instance):
- Rate limit (requests/minute/tenant):
- Profile (smoke/capacity/soak/spike), users, spawn rate, duration:
- Request mix (round-trip / streaming / long / probe weights):
- Caps: max requests, spend cap, approved window, watcher:
- Memory mode (mock/real/off), seed:

## Results

- Total requests:
- Successful throughput (req/s):
- p50 / p95 / p99 latency (s):
- Streaming time-to-first-token p50 / p95 (s):
- Error ratio excluding 429:
- 429 ratio:
- Memory-check failures:
- Provider tokens (input/output) and estimated cost, with price source/date:
- Threshold verdict (pass/fail per budget):

## Notes

- What broke first (app, Redis, provider quota, generator):
- Generator headroom (CPU/network; distributed workers?):
- Cleanup verified (conversations reset, Redis size after):
- Follow-ups:
