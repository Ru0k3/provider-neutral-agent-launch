# Contributing

Thanks for helping. This repository has two layers: a provider-neutral
**skill** (`provider-neutral-agent-launch/SKILL.md` plus its references) and
a small **reference service** (`examples/render-agent/`) that proves the
contract in code. Changes to either layer are welcome; keep them separate
in a pull request when you can.

## Ground rules

- **Provider-neutral means neutral.** The core workflow must not hard-code
  one vendor's API key name, model, endpoint, or deployment product.
  Provider specifics belong in an adapter or a reference file.
- **Verify, do not remember.** Model IDs, prices, quotas, and limits change.
  Check the provider's current official documentation before writing any of
  them down, date the claim, or leave the number out. Never invent a price
  or a model name.
- **No secrets, ever.** No real API keys, tokens, or personal data in code,
  tests, issues, or pull requests. CI runs a gitleaks scan; a hit blocks
  the change.
- **External writes start safe.** Anything that sends, posts, pays, deletes,
  or mutates production data starts disabled, mocked, or dry-run, behind an
  approval gate.
- **Smallest change that solves it.** Prefer a focused fix over a rewrite.

## Skill layout

The skill lives in `provider-neutral-agent-launch/`; that folder is the
installable unit. Edit files there directly.

## Local setup

Python 3.11 or newer:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
pre-commit install
```

## Running checks

```bash
pytest -m "not integration" -q          # unit suite, no network, no keys
ruff check tests scripts examples provider-neutral-agent-launch/scripts       # lint
ruff format --check tests               # formatting (tests today)
mypy examples/render-agent/app.py scripts/ provider-neutral-agent-launch/scripts/   # basic type check
python scripts/verify_provider_contracts.py  # offline provider shapes
```

Coverage is gated in CI at a 93% floor for the example service plus
`scripts/`; run it locally with:

```bash
pytest -m "not integration" --cov=examples/render-agent --cov=scripts --cov-fail-under=93
```

Live provider tests are opt-in and cost money. They run only with
`RUN_LIVE_INTEGRATION=true` plus the provider's key in your environment;
see the README's testing section. Never make a paid call part of the
default suite.

## Tests

- New behavior needs a test; a bug fix needs a test that fails before the
  fix. Mock provider transport (`urlopen`) instead of calling real APIs.
- Tests must be isolated: use `monkeypatch` for environment, the shared
  fixtures in `tests/conftest.py` for clients and conversation IDs, and
  never rely on another test's state or on test order.
- Assert values, not substrings, where a value exists (metric counts,
  `Retry-After`, full payloads).

## Evals

Skill behavior changes should be checked against `evals/cases.jsonl` using
`evals/rubric.md`. If a real failure is not covered, add a case for it.
Record runs under `evals/results/` as described in `evals/README.md`.

## Pull requests

Use the template, state how you verified the change (exact commands and
results), and update `README.md` / `CHANGELOG.md` when behavior, layout, or
commands change. CI must be green: tests on Python 3.11–3.13, lint, type
check, coverage floor, secret scan, dependency audit, Docker/Compose
validation, and Terraform validation.

## Security issues

Do not open a public issue for a vulnerability. Follow `SECURITY.md`.

## Lessons from the 2.1.0 swarm (reusable)

- Split parallel work by file ownership, never by topic alone: one writer
  per file, one integrator who owns merges, commits, and the final report.
- Coverage lanes that only add tests find real bugs. Write the failing
  test first, fix the smallest root cause, and keep the test as the
  regression. A strict `xfail` is a bug report with an expiry date.
- Platform facts rot fast. Verify on the official page the same day, date
  the claim, and write "check current pricing" instead of guessing.
- A neutral contract is only neutral where a switch test proves it: same
  input, tools, and schema through every provider, changing only env.
