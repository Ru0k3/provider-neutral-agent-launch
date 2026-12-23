# Locust load testing

This load test targets an already deployed agent endpoint with authenticated
tenant traffic: varied prompts, two-turn conversations with a structured
memory check, streaming with time-to-first-token, a long-conversation
profile, and a rate-limit probe.

Rules the test enforces itself:

- **429 is never success.** Rate-limited responses are recorded under
  `<name>:429` and judged against a separate 429 budget, excluded from the
  error budget. Overload cannot look like a pass.
- **Fail fast without a key.** Auth is required by default; no
  `LOAD_TEST_API_KEY`, no run.
- **Production needs approval.** A non-localhost host requires
  `LOAD_TEST_APPROVED=true`: a written load window, max users and duration,
  a provider spend cap, and someone watching who can abort.
- **Hard request cap.** `LOAD_TEST_MAX_REQUESTS` (default 5000) aborts the
  run when reached. Set it from your spend cap: requests x worst-case
  tokens per request x your model's price. There is no safe universal
  number, so do the arithmetic for your provider.
- **Thresholds decide pass/fail.** Error ratio, 429 ratio, p95, p99, and
  memory failures are checked at the end; any breach exits non-zero, so CI
  can gate on it.

Tenant identity must be derived from the authenticated API key on the
server. The test sends `X-Tenant-ID` because the reference app accepts it,
but a server that trusts that header without binding it to the key allows
tenant spoofing. Set `LOAD_TEST_TENANT_MISMATCH_PROBE=true` to add a task
that sends a mismatched tenant header and expects 401/403.

## Install

Locust is pinned exactly in `requirements.txt`; upgrade it deliberately and
re-run the smoke profile.

```bash
python -m venv .venv-loadtest
source .venv-loadtest/bin/activate
python -m pip install -r loadtest/requirements.txt
```

## Generate and configure a tenant key

Use a dedicated load-test tenant so its state, rate limits, and spend are
isolated and easy to clean up:

```bash
export LOAD_TEST_API_KEY="a-long-random-test-key"
# Key via stdin, never argv (shell history / process list):
export AGENT_API_KEYS="{\"load-test-tenant\":\"$(printf %s "$LOAD_TEST_API_KEY" | python scripts/hash_api_key.py)\"}"
export LOAD_TEST_TENANT="load-test-tenant"
```

Configure the same `AGENT_API_KEYS` and `REQUIRE_API_KEY=true` on the
service. Keep the clear key only in the shell session or a secret manager.

## Profiles

`LOAD_TEST_PROFILE` sets think time and default budgets; users, spawn rate,
and duration come from the CLI. Always start with smoke.

| Profile  | Think time | Use | Suggested CLI shape |
|----------|------------|-----|---------------------|
| smoke    | 1–3s       | wiring, auth, memory check | 2 users, 1/s, 1m |
| capacity | 0.5–2s     | find sustainable throughput | ramp users until p95/429 budget breaks |
| soak     | 2–5s       | leaks, state growth, drift | moderate users, 30m+ |
| spike    | 0.05–0.25s | burst behaviour, 429 handling | sudden spawn, short run, high 429 budget |

```bash
docker compose up --build -d redis agent   # mock provider by default
LOAD_TEST_PROFILE=smoke locust -f loadtest/locustfile.py \
  --host http://127.0.0.1:8000 --headless \
  --users 2 --spawn-rate 1 --run-time 1m --csv loadtest/results
```

Memory check modes: `LOAD_TEST_MEMORY_MODE=mock` (default) asserts the mock
reports the exact prior-turn count; `real` asserts a real model repeats the
code word; `off` skips it. Do not judge a real provider by mock wording or
vice versa. Run against at least two app instances (or a scale-out
deployment) when validating shared state; one instance can pass on
in-memory fallback alone.

Cleanup: each user resets its conversation on stop
(`LOAD_TEST_CLEANUP=false` disables), long conversations clean up after
themselves, and the dedicated tenant plus the app's conversation TTL are
the backstop. Check Redis size after soak runs anyway.

## Thresholds and caps (environment)

| Variable | Default | Meaning |
|----------|---------|---------|
| `LOAD_TEST_MAX_REQUESTS` | 5000 | hard abort cap (spend control) |
| `LOAD_TEST_MAX_ERROR_RATIO` | 0.01 | non-429 error budget |
| `LOAD_TEST_MAX_429_RATIO` | per profile | rate-limit budget |
| `LOAD_TEST_MAX_P95_SECONDS` | per profile | p95 latency budget |
| `LOAD_TEST_MAX_P99_SECONDS` | 2x p95 | p99 latency budget |
| `LOAD_TEST_LONG_TURNS` | 10 | turns in the long-conversation task |
| `LOAD_TEST_SEED` | 1234 | prompt/code-word seed for reproducibility |

Abort rules during a run: stop immediately if error ratio or provider spend
runs past the agreed cap, if production users are affected, or if the
provider starts throttling other traffic. The request cap is a backstop,
not a substitute for watching.

## Distributed generation

One Locust process can become the bottleneck before the agent does. For
higher concurrency, run a master plus workers
(`locust --master` / `locust --worker --master-host ...`) on separate
machines, and check generator CPU/network: if the generator is saturated,
you are measuring the generator. Keep the same profile, caps, and tenant
across workers; the request cap is per-process, so divide it by worker
count.

## Recording results

Copy `RESULTS-TEMPLATE.md` per run and fill it in. Keep Locust CSV output
out of Git unless it is a deliberately reviewed benchmark artifact.
