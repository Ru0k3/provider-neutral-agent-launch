# Project layout scaffold

Create only the v0 tree. Add a folder when its row in "Add when" is true,
not before. Vendor names live only in `agent/adapter.*`; core code speaks
the neutral contract (SKILL.md §8).

```text
<project>/
├── README.md              # job, run command, owner, kill switch
├── build-sheet.json       # single record: provider, host, cost, evals, owner (§16)
├── .env.example           # names only, no secrets (copy from templates/)
├── .gitignore             # must include: .env, __pycache__/, evals/results/local/local/
├── agent/
│   ├── instructions.md    # versioned prompt; an edit is a release (§13)
│   ├── adapter.<ext>      # ONLY file that knows the model vendor
│   ├── tools/             # one file per tool, each with its §9 spec
│   └── schemas/           # neutral structured-output schemas
├── app/                   # api/ worker/ ui/ — only what the channel needs
├── evals/
│   ├── cases.jsonl        # copy from templates/, then replace examples
│   └── results/           # dated run records: suite version, pass rate, flips
├── tests/
│   ├── contract/          # same tests pass on mock + second provider (§8 gate)
│   └── unit/
├── LAUNCH.md             # assumptions log, copied from templates/assumptions-log.md
├── docs/
│   ├── cost-worksheet.md  # copy from templates/
│   ├── launch-checklist.md
│   └── decisions/         # 0001-<slug>.md, copy decision-record.md per decision
├── deploy/                # Dockerfile / host config example, no secrets
└── ops/
    └── runbook.md         # copy incident-runbook.md; fill kill switch first
```

## Start (run in the new project folder)

```bash
mkdir -p agent/tools agent/schemas app evals/results tests/contract tests/unit \
         docs/decisions deploy ops
cp -n <skill>/templates/.env.example .env.example
cp -n <skill>/templates/eval-cases.jsonl evals/cases.jsonl
cp -n <skill>/templates/assumptions-log.md LAUNCH.md
cp -n <skill>/templates/cost-worksheet.md docs/cost-worksheet.md
cp -n <skill>/templates/launch-checklist.md docs/launch-checklist.md
cp -n <skill>/templates/decision-record.md docs/decisions/0001-provider-and-host.md
cp -n <skill>/templates/incident-runbook.md ops/runbook.md
printf '.env\n__pycache__/\n' >> .gitignore
```

## Add when

| Add | Only when |
|---|---|
| `agent/memory.*`, vector store | the job needs memory across sessions (§11) |
| `app/worker/`, queue config | runs are long, scheduled, or must survive restarts (§13) |
| `app/ui/` | users need a screen, not just an API/chat channel (§14) |
| `ops/dashboards/`, `ops/alerts/` | first real users; alerts must reach a human (§13) |
| second `agent/adapter.*` | portability gate or fallback is being tested (§5, §8) |

Do not scaffold multi-agent folders, a plugin system, or per-provider
copies of core code. That is lock-in and bloat, not readiness.
