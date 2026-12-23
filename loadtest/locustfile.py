"""Load profiles for the provider-neutral agent.

Safety first, because these requests can spend real provider money:

- Fails fast if auth is required (default) and LOAD_TEST_API_KEY is unset.
- Fails fast against a non-localhost host unless LOAD_TEST_APPROVED=true,
  which means: written load window, owner watching, spend cap agreed.
- Hard request cap (LOAD_TEST_MAX_REQUESTS) aborts the run when hit.
- 429s are recorded under their own names and judged against a separate
  budget. They are never counted as success, and never mixed into the
  error budget either.

Profiles (LOAD_TEST_PROFILE): smoke, capacity, soak, spike. The profile
sets think time and default thresholds; users/spawn-rate/run-time still
come from the locust CLI. See loadtest/README.md for commands and caps.

Tenant identity must come from the authenticated API key on the server.
X-Tenant-ID is sent only because the reference app accepts it as a hint;
if the server trusts the header without binding it to the key, tenant
isolation can be spoofed. LOAD_TEST_TENANT_MISMATCH_PROBE=true adds a task
that sends a mismatched tenant header and expects rejection.
"""

import json
import os
import random
import threading
import time
import uuid

from locust import HttpUser, events, task


def _env_bool(name, default):
    return os.getenv(name, str(default)).lower() in {"1", "true", "yes"}


def _env_float(name, default):
    return float(os.getenv(name, str(default)))


PROFILE = os.getenv("LOAD_TEST_PROFILE", "smoke").lower()
PROFILES = {
    # name: (wait_min_s, wait_max_s, default p95 budget s, default 429 budget)
    "smoke": (1.0, 3.0, 30.0, 0.0),
    "capacity": (0.5, 2.0, 30.0, 0.01),
    "soak": (2.0, 5.0, 30.0, 0.01),
    "spike": (0.05, 0.25, 60.0, 0.20),
}
if PROFILE not in PROFILES:
    raise SystemExit(f"LOAD_TEST_PROFILE must be one of {sorted(PROFILES)}, got {PROFILE!r}")
WAIT_MIN, WAIT_MAX, DEFAULT_P95, DEFAULT_429_BUDGET = PROFILES[PROFILE]

API_KEY = os.getenv("LOAD_TEST_API_KEY", "")
REQUIRE_AUTH = _env_bool("LOAD_TEST_REQUIRE_AUTH", True)
if REQUIRE_AUTH and not API_KEY:
    raise SystemExit(
        "LOAD_TEST_API_KEY is not set and LOAD_TEST_REQUIRE_AUTH is true. "
        "Refusing to run unauthenticated or fail for the wrong reason. "
        "Set a dedicated load-test tenant key, or set "
        "LOAD_TEST_REQUIRE_AUTH=false only for a local mock with auth off."
    )

MAX_REQUESTS = int(os.getenv("LOAD_TEST_MAX_REQUESTS", "5000"))
MEMORY_MODE = os.getenv("LOAD_TEST_MEMORY_MODE", "mock").lower()  # mock|real|off
LONG_TURNS = int(os.getenv("LOAD_TEST_LONG_TURNS", "10"))
CLEANUP = _env_bool("LOAD_TEST_CLEANUP", True)
MISMATCH_PROBE = _env_bool("LOAD_TEST_TENANT_MISMATCH_PROBE", False)
SEED = int(os.getenv("LOAD_TEST_SEED", "1234"))

_counter = threading.Lock()
_request_count = 0
_memory_failures = 0


def _count_request(environment):
    """Hard spend/abort cap: stop the whole run past MAX_REQUESTS."""
    global _request_count
    with _counter:
        _request_count += 1
        over = _request_count > MAX_REQUESTS
    if over and environment is not None and environment.runner is not None:
        print(f"LOAD_TEST_MAX_REQUESTS={MAX_REQUESTS} reached; aborting run")
        environment.runner.quit()


@events.test_start.add_listener
def _check_host(environment, **_kwargs):
    host = (environment.host or "").lower()
    local = any(h in host for h in ("127.0.0.1", "localhost", "[::1]"))
    if host and not local and not _env_bool("LOAD_TEST_APPROVED", False):
        raise SystemExit(
            f"Refusing to load test non-local host {environment.host!r} without "
            "LOAD_TEST_APPROVED=true. Approval means a written load window, "
            "max users/duration, a provider spend cap, and someone watching."
        )
    print(
        f"profile={PROFILE} max_requests={MAX_REQUESTS} memory_mode={MEMORY_MODE} "
        f"cleanup={CLEANUP} seed={SEED}"
    )


@events.test_stop.add_listener
def _thresholds(environment, **_kwargs):
    """Exit criteria. Any breach sets a non-zero process exit code."""
    stats = environment.stats
    total = stats.total
    if total.num_requests == 0:
        print("FAIL: no requests were made")
        environment.process_exit_code = 1
        return

    rate_limited = sum(
        entry.num_requests
        for (name, _method), entry in stats.entries.items()
        if name.endswith(":429")
    )
    other_errors = total.num_failures - sum(
        entry.num_failures
        for (name, _method), entry in stats.entries.items()
        if name.endswith(":429")
    )
    non_429_requests = total.num_requests - rate_limited
    error_ratio = other_errors / non_429_requests if non_429_requests else 0.0
    ratio_429 = rate_limited / total.num_requests
    p95_ms = total.get_response_time_percentile(0.95) or 0
    p99_ms = total.get_response_time_percentile(0.99) or 0

    max_error = _env_float("LOAD_TEST_MAX_ERROR_RATIO", 0.01)
    max_429 = _env_float("LOAD_TEST_MAX_429_RATIO", DEFAULT_429_BUDGET)
    max_p95_s = _env_float("LOAD_TEST_MAX_P95_SECONDS", DEFAULT_P95)
    max_p99_s = _env_float("LOAD_TEST_MAX_P99_SECONDS", max_p95_s * 2)

    checks = [
        ("error ratio (excluding 429)", error_ratio, max_error),
        ("429 ratio", ratio_429, max_429),
        ("p95 seconds", p95_ms / 1000, max_p95_s),
        ("p99 seconds", p99_ms / 1000, max_p99_s),
        ("memory failures", _memory_failures, 0),
    ]
    failed = False
    for label, value, budget in checks:
        ok = value <= budget
        failed = failed or not ok
        print(f"{'PASS' if ok else 'FAIL'}: {label} = {value:.4g} (budget {budget:.4g})")
    print(
        f"requests={total.num_requests} rate_limited={rate_limited} "
        f"other_errors={other_errors}"
    )
    if failed:
        environment.process_exit_code = 1


PROMPTS = [
    "Summarise this in one sentence: {topic}.",
    "Give me three bullet points about {topic}.",
    "What is one risk with {topic}, and how would you reduce it?",
    "Explain {topic} like I am new to it, in two sentences.",
    "Draft a short checklist for {topic}.",
]
TOPICS = [
    "database backups", "API rate limiting", "container health checks",
    "secret rotation", "queue retries", "cache invalidation",
    "rolling deploys", "log retention", "tenant isolation", "cost alerts",
]
CODE_WORDS = ["blue", "harbor", "tulip", "orbit", "cedar", "velvet", "quartz", "meadow"]


class AgentUser(HttpUser):
    """Authenticated tenant traffic with varied prompts and conversations."""

    def wait_time(self):
        return random.uniform(WAIT_MIN, WAIT_MAX)

    def on_start(self):
        self.rng = random.Random(SEED + uuid.uuid4().int % 1_000_000)
        self.tenant_id = os.getenv("LOAD_TEST_TENANT", "load-test-tenant")
        self.conversation_id = f"locust-{uuid.uuid4()}"
        self.code_word = self.rng.choice(CODE_WORDS)
        self.headers = {
            "X-API-Key": API_KEY,
            "X-Tenant-ID": self.tenant_id,
            "Content-Type": "application/json",
        }

    def on_stop(self):
        # Clean up this user's conversation so load tests do not leave state
        # behind. The dedicated load-test tenant/namespace plus the app's
        # conversation TTL are the backstop if cleanup itself fails.
        if CLEANUP:
            try:
                self.client.post(
                    "/run",
                    json={"conversation_id": self.conversation_id, "input": "cleanup", "reset": True},
                    headers=self.headers,
                    name="cleanup:reset",
                )
            except Exception:
                pass

    def _post_run(self, payload, name, headers=None):
        """POST /run. Returns parsed JSON on 200, None otherwise.

        429 is recorded as a failure under "<name>:429" so it is visible,
        separately budgeted, and never a success.
        """
        _count_request(self.environment)
        with self.client.post(
            "/run", json=payload, headers=headers or self.headers,
            name=name, catch_response=True,
        ) as response:
            if response.status_code == 429:
                # Rename before recording so stats keep 429 separate from
                # real errors and from successes under the base name.
                response.request_meta["name"] = f"{name}:429"
                response.failure("rate limited (429); counted against the 429 budget")
                return None
            if response.status_code != 200:
                response.failure(f"returned {response.status_code}: {response.text[:200]}")
                return None
            try:
                return response.json()
            except (ValueError, json.JSONDecodeError):
                response.failure("200 response was not JSON")
                return None

    def _check_memory(self, data, prior_turns):
        """Structured memory assertion, separate for mock and real providers.

        mock: the reference mock reports exactly how many prior turns it saw.
        real: the model must repeat the code word it was told.
        """
        global _memory_failures
        if MEMORY_MODE == "off" or data is None:
            return True
        output = str(data.get("output", ""))
        if MEMORY_MODE == "mock":
            ok = f"remembered {prior_turns} prior turns" in output
        else:
            ok = self.code_word.lower() in output.lower()
        if not ok:
            with _counter:
                _memory_failures += 1
        return ok

    @task(4)
    def conversation_round_trip(self):
        topic = self.rng.choice(TOPICS)
        first = self._post_run(
            {"conversation_id": self.conversation_id,
             "input": f"Remember the code word: {self.code_word}. "
                      + self.rng.choice(PROMPTS).format(topic=topic)},
            name="run:first-turn",
        )
        if first is None:
            return
        second = self._post_run(
            {"conversation_id": self.conversation_id,
             "input": "What was the code word? Answer with just the word."},
            name="run:follow-up",
        )
        if second is not None and not self._check_memory(second, prior_turns=1):
            events.request.fire(
                request_type="POST", name="run:memory-check",
                response_time=0, response_length=0,
                exception=Exception(
                    f"memory check failed (mode={MEMORY_MODE}); check shared "
                    "state (REDIS_URL), tenant config, and provider behaviour"
                ),
                context={},
            )

    @task(2)
    def streaming(self):
        """POST /stream, measuring time to first token and total time."""
        _count_request(self.environment)
        payload = {
            "conversation_id": f"locust-stream-{uuid.uuid4()}",
            "input": self.rng.choice(PROMPTS).format(topic=self.rng.choice(TOPICS)),
        }
        started = time.perf_counter()
        first_token_at = None
        chunks = 0
        try:
            with self.client.post(
                "/stream", json=payload, headers=self.headers,
                name="stream:total", stream=True, catch_response=True,
            ) as response:
                if response.status_code == 429:
                    response.request_meta["name"] = "stream:total:429"
                    response.failure("rate limited (429); counted against the 429 budget")
                    return
                if response.status_code != 200:
                    response.failure(f"stream returned {response.status_code}")
                    return
                for chunk in response.iter_content(chunk_size=None):
                    if chunk:
                        chunks += 1
                        if first_token_at is None:
                            first_token_at = time.perf_counter()
                if chunks == 0:
                    response.failure("stream returned no chunks")
                    return
        except Exception as exc:  # connection drop mid-stream etc.
            events.request.fire(
                request_type="POST", name="stream:disconnect",
                response_time=(time.perf_counter() - started) * 1000,
                response_length=0, exception=exc, context={},
            )
            return
        if first_token_at is not None:
            events.request.fire(
                request_type="POST", name="stream:time-to-first-token",
                response_time=(first_token_at - started) * 1000,
                response_length=0, exception=None, context={},
            )

    @task(1)
    def long_conversation(self):
        """Many turns in one conversation: history growth, cost, truncation."""
        conversation_id = f"locust-long-{uuid.uuid4()}"
        data = self._post_run(
            {"conversation_id": conversation_id,
             "input": f"Remember the code word: {self.code_word}."},
            name="run:long-first",
        )
        if data is None:
            return
        for turn in range(1, LONG_TURNS):
            data = self._post_run(
                {"conversation_id": conversation_id,
                 "input": self.rng.choice(PROMPTS).format(topic=self.rng.choice(TOPICS))},
                name="run:long-turn",
            )
            if data is None:
                return
        final = self._post_run(
            {"conversation_id": conversation_id,
             "input": "What was the code word? Answer with just the word."},
            name="run:long-final",
        )
        if final is not None:
            self._check_memory(final, prior_turns=LONG_TURNS)
        if CLEANUP:
            self.client.post(
                "/run",
                json={"conversation_id": conversation_id, "input": "cleanup", "reset": True},
                headers=self.headers, name="cleanup:reset",
            )

    @task(1)
    def rate_limit_probe(self):
        # Deliberately hammering one tenant is only meaningful when you set
        # the 429 budget for it; results land in run:rate-limit-probe:429.
        self._post_run(
            {"conversation_id": f"locust-probe-{uuid.uuid4()}",
             "input": "Rate-limit probe."},
            name="run:rate-limit-probe",
        )

    @task(1)
    def tenant_mismatch_probe(self):
        if not MISMATCH_PROBE:
            return
        headers = dict(self.headers, **{"X-Tenant-ID": "some-other-tenant"})
        _count_request(self.environment)
        with self.client.post(
            "/run",
            json={"conversation_id": f"locust-mismatch-{uuid.uuid4()}",
                  "input": "Tenant mismatch probe."},
            headers=headers, name="run:tenant-mismatch", catch_response=True,
        ) as response:
            if response.status_code in {401, 403}:
                response.success()
            else:
                response.failure(
                    f"mismatched X-Tenant-ID was not rejected "
                    f"(got {response.status_code}); tenant must be derived "
                    "from the API key, not trusted from the header"
                )
