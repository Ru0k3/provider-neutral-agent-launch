# Templates — copy, fill, delete what you do not use

Copy a file into the project. Do not edit it here. Replace every `<...>`,
delete example rows, and delete any file your workflow step does not need.
An empty template kept "just in case" is bloat.

| Copy this | To | Fill it when (SKILL.md step) |
|---|---|---|
| `project-layout.md` | read only; create the tree it shows | §16 build sheet / layout, before writing code |
| `assumptions-log.md` | `LAUNCH.md (assumptions section)` | §2 inspect + §3 outcome contract; update all the way |
| `decision-record.md` | `docs/decisions/0001-<slug>.md` (one per decision) | §5 provider, §6 runtime, §14 host, §15 migration |
| `cost-worksheet.md` | `docs/cost-worksheet.md` | §7 cost model, before live traffic |
| `.env.example` | `.env.example` (real values only in `.env` / host secrets) | §8 adapter + §12 secrets |
| `eval-cases.jsonl` | `evals/cases.jsonl` | §13 evals; grow it from real failures |
| `launch-checklist.md` | `docs/launch-checklist.md` | §13 launch gate, before external writes go live |
| `incident-runbook.md` | `ops/runbook.md` | §13 reliability + §17 day-2, before launch |

## Eval case fields (`eval-cases.jsonl`, one JSON object per line)

`id` unique slug · `suite` `capability` (can it do the job) or `regression`
(did we break what worked) · `category` e.g. `representative|edge|failure|injection`
· `input` exact user input · `context` prior turns/state, or `null` ·
`expected_outcome` checkable end state, not "good answer" · `must_not` list of
things that fail the case outright · `grader.type`
`deterministic|schema|state|model_judge|human` · `grader.check` the exact
assertion or rubric · `tags` free labels · `trials` runs per case (use >1 for
flaky tasks; report pass@k and pass^k).

Minimum v0 set: 10 representative + 3 edge + 3 failure/injection cases.
Every production failure becomes a new case before its fix ships.
