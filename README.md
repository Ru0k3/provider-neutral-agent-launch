# Provider-Neutral Agent Launch

**Launch an AI agent you can move — swap the model or the host later without a rewrite.**

[![CI](https://github.com/Ru0k3/provider-neutral-agent-launch/actions/workflows/test.yml/badge.svg)](https://github.com/Ru0k3/provider-neutral-agent-launch/actions/workflows/test.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)

A skill plus a small reference service for designing, building, evaluating,
deploying, and operating an AI agent **without locking into one model
vendor or hosting platform**. Model provider, agent runtime, app hosting,
data storage, secrets, and scheduling stay separate decisions — because a
model provider is not the app host, and neither choice should silently
lock in the other.

Version 2.1.0. Last verified against this repository: **23 December 2026**.
Model IDs, prices, quotas, and platform limits change often, so they are
not quoted here as current fact. Check the provider's own documentation
before you commit to one.

## Before / after

| Locked-in agent | With this skill |
|---|---|
| Provider SDK calls spread through the whole app | One neutral contract; vendor code lives in one adapter |
| "Which model?" decided before "what does done look like?" | Outcome and quality bar first, provider scorecard second |
| Host picked because the model vendor suggested it | Hosting decided separately, from the workload shape |
| Demo works, then real users, real bills, no caps | Cost model, spend caps, and alerts set before live traffic |
| Agent can send, post, or pay from day one | Writes start disabled or dry-run, behind an approval gate |
| Switching providers means a rewrite and a prayer | Same contract tests and evals run on the new provider first |

## Who this is for

- Founders and indie hackers shipping a first agent who have not picked a
  provider or a host yet.
- Developers and teams whose agent works locally and now needs auth,
  evals, cost caps, and a real deployment.
- Anyone migrating off one vendor's SDK, or making an agent run on a
  schedule, without starting over.

Not for: one-off prompts or chat answers, pure model trivia, non-agent
software with no LLM, buying hardware, or legal advice.

You need a coding agent that can load skills (for example Claude Code or
Codex). This repo is the skill it loads, plus a reference service; it is
not a standalone app.

## Quickstart (2 minutes to first prompt)

### 1. Install the skill

The installable unit is the `provider-neutral-agent-launch/` folder
(`SKILL.md` plus `references/`, `templates/`, and `scripts/`). Copy it into your agent harness's skills
directory:

```bash
git clone https://github.com/Ru0k3/provider-neutral-agent-launch.git
cp -r provider-neutral-agent-launch/provider-neutral-agent-launch ~/.claude/skills/
# Codex instead: cp -r provider-neutral-agent-launch/provider-neutral-agent-launch ~/.codex/skills/
```

The repo-root `SKILL.md`, `references/`, and `templates/` are generated
byte-identical copies of the canonical files, for tools that look at the
repository root. Edit the canonical copy only; a test fails if the
copies drift.

### 2. Send your first prompt

Most harnesses trigger the skill from its description when your request
matches. You can also name it directly. Copy, paste, change one line:

```text
Use provider-neutral-agent-launch to help me launch a support agent for
my shop. I have not picked a model provider or a host yet.
```

Other good starting points: "My agent is locked into one provider's SDK.
Help me migrate it without a rewrite." · "Design a scheduled agent that
summarizes new tickets every morning and posts a draft for review." ·
"Our demo agent works. What do we need before real users can use it?"

### 3. Answer one decision at a time

The skill does not hand you a form. It checks your repo and context first,
then asks **one decision at a time**, each with a recommended default you
can accept with "ok" — or say "you decide" and it logs the assumption and
moves on. A typical question looks like this:

```text
Decision 3 of ~8 — Budget
Why it matters: this decides free tier vs paid API, and how strong a model we can afford.
1. Free only — $0; rate limits and sleepy hosts; fine for a demo.
2. Small paid, up to ~$20/month ★ recommended — real quotas, no sleep; still cheap.
3. Growing, ~$20–100/month — real volume, stronger model where it pays.
4. Production budget, $100+/month — headroom and support.
5. Something else — tell me the number, or say "you decide".
```

Before building, you get a one-screen confirm-back card: the job, what
"done" means, budget, what the agent may and may not do, and every
assumption made for you. Change one line, or reply "go". The full worked
example — a bad wall of questions versus the guided version — is in
section 2 of [`SKILL.md`](provider-neutral-agent-launch/SKILL.md).

### 4. Optional: run the reference service (mock mode, no keys)

Python 3.11 or newer, from the repository root:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
PROVIDER=mock uvicorn app:app --app-dir examples/render-agent --host 127.0.0.1 --port 8000
```

```bash
curl http://127.0.0.1:8000/health
curl -X POST http://127.0.0.1:8000/run \
  -H 'Content-Type: application/json' \
  -d '{"input":"Summarize this task","system":"Be concise."}'
```

Expected output: `{"status":"ok"}` from `/health`, and a JSON reply from
`/run` with `"output":"Mock agent received: Summarize this task"` plus
usage, tool events, warnings, and a trace ID. On Windows, activate the
venv with `.venv\Scripts\activate` instead of `source`.

That proves the neutral contract end to end with no API key and no spend.
Swap `PROVIDER` later; the app code does not change.

## How it works

```mermaid
flowchart LR
    A[Intake<br/>one decision at a time] --> B[Outcome contract<br/>done = checkable]
    B --> C[Decisions<br/>provider scorecard · cost caps · host]
    C --> D[Build<br/>neutral contract + one adapter]
    D --> E[Evals<br/>capability + regression]
    E --> F[Deploy<br/>shadow, then canary]
    F --> G[Operate<br/>cost, errors, deprecations]
    G -.->|every prod failure becomes an eval case| E
```

It starts from the job, not the vendor: the outcome and how it is graded,
a small v0 with non-goals and a budget, a provider scorecard, the smallest
runtime that fits, a cost model with caps and alerts, a neutral contract
(`AgentResult`, tools, approvals, memory), an eval set, and a hosting
decision made separately from the model decision. External writes —
sending, posting, paying, deleting — start disabled, mocked, or dry-run,
and go live only behind an approval gate bound to the exact payload. It
closes with a primitives recap: provider, runtime, tools, host, database,
secrets location, schedule, eval status, known limits, and next version.

## Platform matrix

Summary only — the dated detail, limits, and sources live in the
references. Anything not listed here is out of scope until it has been
verified the same way.

### Model providers the skill covers

From [`references/provider-adapters.md`](provider-neutral-agent-launch/references/provider-adapters.md)
and [`references/structured-output-and-tools.md`](provider-neutral-agent-launch/references/structured-output-and-tools.md),
verified 23 Dec 2026:

| Provider / platform | Surface the skill targets | Note |
|---|---|---|
| OpenAI | Responses API (Chat Completions for existing code) | Hosted tools and background mode are provider-side; record retention |
| Anthropic Claude | Messages API | Preserve thinking/tool blocks exactly when replaying history |
| Google Gemini | Interactions API for new work; GenerateContent still supported | Developer API and Vertex AI are different columns, not one "Gemini" |
| Mistral | Chat Completions; Agents/Conversations and Responses in preview at last check | Treat preview surfaces as beta; verify status at launch |
| Ollama | Native `/api/chat`, local or Cloud | Local and Cloud differ — Cloud had no structured outputs at last check |
| vLLM | Self-hosted OpenAI-compatible serving | An inference server, not an agent runtime; pin parsers per model |
| Amazon Bedrock · Azure OpenAI/Foundry · Vertex AI | Same model families, cloud-platform columns | Different auth (IAM/Entra), regions, quotas, feature timing — re-verify per feature |
| Cohere · xAI · DeepSeek | Native APIs, plus OpenAI-shaped surfaces with subsets | Strict-schema and tool behaviour differ per surface; DeepSeek final output is JSON mode, not schema |
| Groq · Together · Fireworks · Cerebras · SambaNova · Cloudflare Workers AI | OpenAI-compatible endpoints | Strict tools/schemas are per-model; some `strict` flags are accepted but not enforced |
| OpenRouter · Hugging Face Inference Providers | Aggregators/routers, labelled as such | Second auth/retention/failure domain; pin the underlying provider for schema-critical work |
| LM Studio · llama.cpp server | Local OpenAI/Anthropic/native surfaces | Auth off by default; tool calls parsed from model text can fail silently |

Tool and MCP wiring (approval gates, schema validation, server allowlists) is covered in the same references. The **reference service implements a subset** of this in code: `mock`,
`gemini`, `claude`, `ollama`, and any `openai_compatible` endpoint (see
Providers below). The rest is decision guidance in the references, not
code in this repo.

### Hosting the skill covers

From [`references/hosting-options.md`](provider-neutral-agent-launch/references/hosting-options.md),
verified 23 Dec 2026, with worked total-cost examples:

| Host | Fits | Watch out for |
|---|---|---|
| Oracle Cloud Always Free | Free 24/7 personal or small always-on agent | Home-region only; idle reclamation; Arm capacity and signup can block you |
| Render | Managed web + worker + cron stack | Free Postgres expires in 30 days; price the whole stack, not one service |
| Fly.io | Containers close to users, always-on Machines | Egress is region-priced; India/Africa outbound costs more |
| Koyeb | Small demo web service | Free instance is demo-sized, not production |
| Railway | Simple always-on services | Free sleeps when idle; Hobby price is a floor with included usage |
| Vercel | Frontend plus functions | Function duration caps decide whether a long tool loop fits |
| Cloudflare | Pages, Workers, Durable Objects, Queues | Workers free CPU budget is tiny; orchestration code may not fit |
| Google Cloud Run | Scale-to-zero container APIs | Billing mode changes the free allowance and idle behaviour |
| GitHub Actions / Pages | CI, scheduled automation, static docs | Not a general-purpose production host |
| AWS (new accounts) | Credit-funded or Always Free services, labelled per service | Old 12-month free-tier assumptions may not apply |
| Northflank | Free always-on sandbox, containers or bring-your-own-cloud | Payment method required; sandbox is evaluation, not production |
| Modal | Python serverless, GPU, batch, cron | Scale-to-zero spin-up and billed idle tail; durable storage is US-based |
| Hetzner · DigitalOcean App Platform · Lightsail | Paid VPS / container platform | Check availability and current pricing; region and transfer allowances differ |
| Azure Container Apps / Functions | Scale-to-zero containers and functions with free grants | Legacy Consumption grants do not apply to new Linux work |
| AWS ECS/Fargate · Lambda | Containers and functions on AWS | Price the whole stack; surrounding services are not free |
| Netlify · Replit · Hugging Face Spaces | Frontend/functions, prototypes, demos | Credit caps, sleep, non-persistent disk — not always-on production |
| Kaggle · Colab | Batch training and evals only | Not hosting; free terms ban live web-service use |
| Coolify / Dokku / CapRover | Self-hosted PaaS on your own VPS | Lowest exit cost; you own patching, TLS, and backups |

Data, queue, and storage options (Supabase, Neon, Turso, Upstash,
Convex, Trigger.dev, Inngest, and peers) are covered in the same
reference, along with a discontinued list (Glitch, Cyclic, Fauna, AWS
App Runner for new customers, Deno Deploy) so old guides are recognised
as stale. Prices and limits there are
dated claims: re-verify on the official page before budgeting.

## Templates and evals

- **Build sheet** — one `build-sheet.json` records every decision, source,
  and checked date. Schema: `references/provider-adapters.md`; short form
  in section 16 of [`SKILL.md`](provider-neutral-agent-launch/SKILL.md).
  Check a finished sheet with `python scripts/validate_build_sheet.py
  build-sheet.json` (exit 0 valid, 1 invalid, 2 unreadable).
- **Templates** — [`templates/`](templates/) holds copy-and-fill assets:
  project layout, assumptions log, decision record, cost worksheet,
  `.env.example`, eval cases, launch checklist, incident runbook. Copy
  what a workflow step needs, fill it in your project, delete the rest.
- **Skill evals** — [`evals/`](evals/) holds the cases that test the skill
  itself, a grading rubric, and a run/record guide. Case shape is
  validated in CI; [`evals/README.md`](evals/README.md) explains how to
  run and record them.
- **Worked examples** — three end-to-end shapes (free-tier personal,
  local/private, production with approvals) in
  [`references/worked-examples.md`](provider-neutral-agent-launch/references/worked-examples.md),
  plus the intake example in `SKILL.md` section 2.
- **Failure modes and decision aids** —
  [`references/failure-modes.md`](provider-neutral-agent-launch/references/failure-modes.md)
  (warning, prevention, recovery per failure) and
  [`references/decision-aids.md`](provider-neutral-agent-launch/references/decision-aids.md)
  (cost model, sizing, provider-switch drill, exit plans).

## Reference service

`examples/render-agent/app.py` is a small FastAPI service that proves the
neutral contract in code. It is a reference implementation, not a turnkey
production system: production still needs TLS, a secret manager with
rotation, tool authorization and approvals, backups, alerting, and
incident response. See [`SECURITY.md`](SECURITY.md) for the exact posture.

### Endpoints

| Endpoint | Purpose |
|---|---|
| `GET /health` | Returns exactly `{"status": "ok"}`. Open even when auth is on, for host health checks. |
| `POST /run` | Run one turn. Returns `output`, `conversation_id`, `usage`, `tool_events`, `warnings`, and `trace_id`. |
| `POST /stream` | Stream one turn as text, with normalized provider stream events internally. |
| `DELETE /conversations/{id}` | Delete one conversation's history for the calling tenant/user. |
| `GET /metrics` | Prometheus metrics. Fails closed: needs a valid API key whenever keys are configured, `REQUIRE_API_KEY=true`, or a real provider is selected. Open only in mock demo mode. |

`POST /run` and `POST /stream` accept `input` (max 32,000 characters),
`system` (max 8,000), optional `conversation_id`, and `reset`, plus an
`output_schema` (JSON Schema) and a `tools` list of registry tool names.
On `/run`, tools execute in the loop (side-effecting tools stay denied
until approved) and structured output is schema-validated before it is
returned. On `/stream`, tool calls are surfaced as events, not executed,
and structured output is validated before history is saved. Oversized
or malformed requests get `422`. Provider failures on `/run` get a
generic `502` with no internal detail; on `/stream` the status is
already `200` when a mid-stream failure happens, so the body ends with
the fixed marker `[stream error]` instead.

### Providers

The provider is configuration, not architecture:

| `PROVIDER` | What it calls | Required configuration |
|---|---|---|
| `mock` | Deterministic local echo, for smoke tests | None |
| `gemini` | Google Gemini API | `GEMINI_API_KEY` |
| `claude` | Anthropic Claude Messages API | `ANTHROPIC_API_KEY`, optional `MAX_TOKENS` |
| `ollama` | Native Ollama `/api/chat` | optional `BASE_URL` |
| `openai_compatible` | OpenAI-compatible `/v1/chat/completions` | `BASE_URL`, optional `OPENAI_COMPATIBLE_API_KEY` |

`MODEL` (or the per-provider `GEMINI_MODEL` / `CLAUDE_MODEL` /
`OLLAMA_MODEL` / `OPENAI_COMPATIBLE_MODEL`) is optional: the service
ships dated defaults, verified against official model pages on
23 Dec 2026, so the example runs out of the box. Pin a **current model
ID from the provider's documentation** before production and record the
date you verified it; defaults go stale silently. There is no bare
`openai` provider: OpenAI, Groq, Together, Fireworks, OpenRouter, and
peers all run as `openai_compatible` with their `BASE_URL`, and the key
goes in `OPENAI_COMPATIBLE_API_KEY` whatever the vendor calls it. Provider keys are
sent in headers, never in URLs. Conversation history is translated into
each provider's message format, including Gemini's `model` role for
assistant turns.

### Authentication and isolation

Auth **fails closed**:

- `REQUIRE_API_KEY=true` with no keys configured → `503`, not open access.
- A non-mock provider selected without its key → `503`.
- Mock mode with no auth configured stays open, for local development only.

To turn auth on, set `REQUIRE_API_KEY=true` and `AGENT_API_KEYS` to a JSON
object mapping tenant IDs to SHA-256 hashes of their API keys. Generate a
hash with `python scripts/hash_api_key.py` — it prompts without echoing
(or reads the key from stdin), so the key never lands in shell history
or a process list. Store the mapping in a deployment secret, never in Git. Clients send
the clear key in `X-API-Key`; the tenant is derived from the key, an
optional `X-Tenant-ID` must match it, and `X-User-ID` isolates
conversation history per user within a tenant. `X-User-ID` is a label,
not authentication: only expose it behind a trusted gateway that sets
it from a verified identity, or any key holder can name another user. The same
`conversation_id` in two tenants or for two users is two different
conversations.

Rate limiting is per tenant + user + client IP (`RATE_LIMIT_REQUESTS_PER_MINUTE`, `429` with
a numeric `Retry-After`), and repeated failed authentication is rate
limited too. History lives in process memory by default and in Redis when
`REDIS_URL` is set — use Redis for any multi-instance deployment — bounded
by `MAX_CONVERSATION_TURNS` and `CONVERSATION_TTL_SECONDS`.

## Deployment

Pick the guide that matches your host; each states its own prerequisites
and access model, and prices/limits must be re-verified with the platform:

- `examples/render-agent/render.yaml` — Render Blueprint for the service.
- `deploy/cloud-run/` — container deployment to Google Cloud Run.
- `infra/terraform/` — Terraform for Cloud Run, Secret Manager, and
  optional Memorystore Redis. Use a remote backend; state can hold secrets.
- `Dockerfile` + `docker-compose.yml` — local container stack (agent,
  Ollama, Redis, optional monitoring profile).
- `monitoring/` — Prometheus and Grafana. `/metrics` is not public data;
  keep it private or authenticated.
- `loadtest/` — Locust profile and runbook. Never load-test production
  without an approved window and spend limits.

Deploy `PROVIDER=mock` first, prove `/health` and `/run`, then add the
real provider key through the host's secret manager.

## Testing and CI

```bash
pytest -m "not integration" -q
ruff check tests scripts examples && ruff format --check tests
mypy examples/render-agent/app.py scripts/
python scripts/verify_provider_contracts.py
pytest -m "not integration" --cov=examples/render-agent --cov=scripts --cov-fail-under=93
```

At 2.1.0 the suite is 1,509 passing tests with 97% branch coverage on
the example service and 95% including `scripts/` (CI floor 93). The
default suite needs no network and no keys (provider transport is
faked) and covers skill packaging, the `/run` contract, auth and
tenant/user isolation, rate limits, memory bounds, Redis paths,
streaming parsers including malformed streams, malformed provider
payloads, metrics, and the helper scripts. Live provider tests make real,
paid calls and run only with `RUN_LIVE_INTEGRATION=true` plus credentials
in the environment — use a restricted test key and spending limits.

CI (`.github/workflows/test.yml`) runs on push/PR to `main`, weekly, and
on manual dispatch: lint/format, Mypy, tests on Python 3.11–3.13,
coverage floor, gitleaks, pip-audit, Docker/Compose/YAML validation, and
Terraform checks; link check and load-test smoke run on schedule or
dispatch, and the live-integration job is manual-only with step-level
secrets. Dependency updates are reviewed manually — no Dependabot
version-update bot, by choice.

## Honest limits

- This is guidance plus a reference service, not a hosted product. You
  still own your provider accounts, keys, bills, and day-2 operations.
- "Provider-neutral" is a claim you earn per build: the same contract
  tests and evals must pass on a mock **and** a second real provider or a
  local model. Until then, the honest label is `portability: untested`.
- The reference service implements five provider modes (above). Other
  providers in the matrix are covered as decision guidance, not code.
- Provider and platform facts in the references are dated 23 Dec 2026
  and will rot. The skill's rule is to re-verify on the official source
  and delete claims that no longer verify — follow it.
- Free tiers sleep, pause, expire, and get reclaimed. The hosting
  reference says which; none of them is production-grade by default.
- The eval cases test the skill's behaviour in a harness; there is no
  bundled runner, because the harness is part of what is being tested.
- Tool approval in the reference service is by tool name; the approval
  callback receives the exact arguments, and production code should bind
  approval to the exact payload. Tool events carry the arguments, so do
  not put secrets in tool inputs.
- The tool loop replays reconstructed tool calls/results; provider
  thinking blocks and thought signatures are not preserved verbatim, so
  a provider that requires them may reject later rounds. Thinking models
  may also need a higher `MAX_TOKENS` than the 512 default.
- Any tenant key can read global `/metrics`; there is no admin scope.
  Keep metrics on a private network or behind a header-injecting proxy.

## Repository layout

```text
provider-neutral-agent-launch/   # canonical, installable skill (SKILL.md + references/ + templates/ + scripts/)
SKILL.md, references/, templates/  # generated byte-identical copies for root-lookup tools
examples/render-agent/           # reference FastAPI service (+ Render Blueprint)
evals/                           # skill eval cases, rubric, run guide
docs/share-kit.md                # draft launch copy (not posted anywhere)
tests/, scripts/                 # test suite; key hashing, contract checks, benchmark, build-sheet validator
deploy/, infra/                  # Cloud Run guide; Terraform for Cloud Run + secrets
monitoring/, loadtest/           # Prometheus/Grafana setup; Locust profile and runbook
Dockerfile, docker-compose.yml   # local container stack
.github/workflows/test.yml       # CI
```

## Contributing and security

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for setup, the canonical-copy rule, and test
expectations. Report vulnerabilities privately per [`SECURITY.md`](SECURITY.md), not in
a public issue. Release history is in [`CHANGELOG.md`](CHANGELOG.md).

## Related repositories

The concrete daily briefing application built from these patterns lives
in [`daily-industry-briefing-agent`](https://github.com/Ru0k3/daily-industry-briefing-agent).
This repository stays the reusable framework and reference implementation.

## License

Apache-2.0. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).
