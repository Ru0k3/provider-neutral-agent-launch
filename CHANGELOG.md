# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions
follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html). The
skill frontmatter `metadata.version`, `pyproject.toml`, and this file move together;
a test enforces that they match.

## [Unreleased]

- Ponytail cleanup: removed the byte-identical root copy of the skill
  (the installable `provider-neutral-agent-launch/` folder is now the only
  copy), the orphaned `scripts/benchmark_providers.py`, generic `NOTICE`,
  solo-owner `CODEOWNERS`, and `pytest.ini` (config merged into
  `pyproject.toml`). Test-only pins dropped from the example service
  requirements. Daily briefing agent named as the first agent created
  with this skill.

## [2.1.0] - 2026-12-23

A coverage and usability release: the skill now guides the conversation
instead of handing over a form, the platform references cover more ground
with dated sources, and the test suite reaches the paths it used to skip.

### Added

- Interactive intake in the skill: inspect the repo and context before
  asking, then one decision at a time — why it matters, 2–4 concrete
  options with trade-offs, a marked recommended default, and an escape
  ("you decide" logs an assumption and moves on). Answers branch what
  comes next (free-only, sensitive data, write tools, real-time, batch),
  progress is shown as "Decision N of ~M", and intake ends with a
  confirm-back card and an assumptions log before anything is built.
- Wider platform coverage in the references, verified against official
  sources on 23 Dec 2026 (50+ named providers, hosts, and data services):
  OpenAI, Anthropic Claude, Google Gemini, Mistral, Ollama, vLLM,
  Cohere, xAI, DeepSeek, Groq, Together, Fireworks, Cerebras, SambaNova,
  Cloudflare Workers AI, LM Studio, and llama.cpp; OpenRouter and
  Hugging Face Inference Providers labelled as aggregators; the
  Bedrock / Azure OpenAI / Vertex AI platform axis; and hosting from
  Oracle Cloud Always Free, Render, Fly.io, Koyeb, Railway, Vercel,
  Cloudflare, and Cloud Run to Northflank, Modal, Hetzner, DigitalOcean,
  Azure Container Apps/Functions, AWS ECS/Fargate/Lightsail/Lambda,
  Netlify, Replit, Hugging Face Spaces, and self-hosted Coolify/Dokku/
  CapRover, plus Supabase/Convex/Trigger.dev/Inngest as state and jobs
  layers and a discontinued list (Glitch, Cyclic, Fauna, App Runner for
  new customers, Deno Deploy) so stale guides are recognised as stale.
  Figures that could not be verified say "check current pricing".
- Copy-and-fill templates (layout, assumptions log, decision record,
  cost worksheet, `.env.example`, eval cases, launch checklist, incident
  runbook), three worked examples, a failure-mode library, decision aids
  (cost model, sizing, provider-switch drill, exit plans), and a
  build-sheet validator script.
- Skill self-evals expanded to 64 cases: trigger should/should-not/
  clarify, scripted intake, and platform-choice reasoning, with a
  CI-wired checker.
- Test coverage: 120 → 1,509 passing tests. Branch coverage on the example
  service 76% → 97%; `scripts/` joined the coverage source (95% total)
  and the CI floor rose from 75 to 93.

### Changed

- README rewritten as a landing page: one-line promise, before/after
  contrast, who it is for and not for, a 2-minute quickstart (install,
  first prompt, interactive-question demo, mock-mode run), a flow
  diagram, a platform matrix that separates what the skill covers from
  what the reference service implements, and an honest-limits section.
- Freshness discipline stated everywhere it matters: model IDs, prices,
  quotas, and platform limits in the references are dated claims to
  re-verify on the official source, and claims that no longer verify get
  deleted rather than reworded.

### Fixed

Bugs the new tests exposed, each kept as a regression test: base-URL
validation bypasses (IPv6 literals over plain http, trailing-dot and
IPv4-mapped metadata hosts, invalid ports); a stale Redis client after a
failed rebuild; corrupt stored history/counters crashing instead of
starting fresh or returning 503; history trimming and truncation
inconsistencies; tool arguments reaching handlers without schema
validation; the tool loop executing tools the caller never selected;
structured output returned without schema validation; an expired
deadline silently replaced; unknown providers raising `KeyError`;
streaming output caps discarding the done/usage event; provider-raw
`finish_reason` values (`STOP`, `end_turn`) instead of one neutral
vocabulary; and `/metrics` staying open when API keys were configured.

## [2.0.0] - 2026-12-23

A hardening release across the skill, the reference service, and the
repository itself. Behavior that used to fail open now fails closed, and
claims that could not be verified were removed rather than reworded.

### Added

- Skill entry-mode router, outcome contract, provider scorecard, cost
  model with caps and alerts, approval contract bound to the exact payload,
  memory/data architecture guidance, eval/observability/reliability and
  release gates, migration branch, and day-2 operations guidance.
- Canonical skill copy decision: `provider-neutral-agent-launch/` is the
  installable unit; the repo-root `SKILL.md` and `references/` are
  generated byte-identical copies, enforced by a test.
- Reference service contract: `/run` returns `output`, `conversation_id`,
  `usage`, `tool_events`, `warnings`, and `trace_id`; structured output via
  `output_schema`; a tool registry path; `DELETE /conversations/{id}`;
  per-user isolation with `X-User-ID`.
- Eval suite under `evals/`: 12 cases, a grading rubric, and a run/record
  guide. Case shape is validated in CI.
- Repository hygiene: `pyproject.toml` with pinned dev tooling,
  `CONTRIBUTING.md`, `SECURITY.md`, `NOTICE`, issue and pull-request
  templates, `CODEOWNERS`, and pre-commit hooks. No Dependabot
  version-update bot, by choice: dependency bumps are reviewed manually.

### Changed

- Authentication fails closed: `REQUIRE_API_KEY=true` with no configured
  keys, or a non-mock provider without its key, returns `503` instead of
  serving traffic. Mock mode without auth stays open for local development.
- `/metrics` requires a valid API key when `REQUIRE_API_KEY=true`;
  `/health` returns exactly `{"status": "ok"}` and stays open.
- Input is capped (32,000 characters; system prompt 8,000) with `422` on
  overflow. Provider failures return a generic `502` that leaks no internal
  detail or credentials. Repeated failed authentication is rate limited.
- The Gemini API key travels in the `x-goog-api-key` header, never in the
  request URL.
- CI: Python 3.11/3.12/3.13 matrix, coverage floor with an uploaded
  report, Ruff lint and format checks, scoped Mypy, gitleaks secret scan,
  pip-audit, Docker build and Compose validation, YAML/JSON parsing,
  Terraform format/validate with a pinned version plus TFLint and Checkov,
  weekly scheduled runs with a documentation link check, a manual load-test
  smoke, and a manual live-integration job whose secrets are injected at
  step level only and which fails if every test skips.
- README rewritten to match the actual layout, endpoints, environment
  variables, and CI. Model examples now say to verify the current model ID
  in provider documentation instead of presenting a remembered one.

### Removed

- Committed test-run output files (`tests/test-output.txt`,
  `tests/provider-contract-output.txt`) and the README references to them.
  CI artifacts replace them; stale output is worse than none.
- Unverifiable hosting catalogue claims and dead platform entries from the
  hosting reference, replaced with a shorter dated decision reference.
