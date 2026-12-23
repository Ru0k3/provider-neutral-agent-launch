# Assumptions log — <project>

Rule: pick a sensible default, write it here, and proceed. The user can
correct a stated assumption faster than answer twenty questions. An
assumption with no verify step and no expiry is a hidden decision — do not
leave one. Review open rows weekly until launch, monthly after.

Status: `open` (not yet checked) · `verified` (evidence linked) ·
`wrong` (keep the row, note what replaced it) · `expired` (re-decide).

| # | Assumption | Why / default source | If wrong, what breaks | Verify how + by when | Owner | Status |
|---|---|---|---|---|---|---|
| 1 | <e.g. 200 runs/day, peak 10/min> | <user estimate / §2 default> | <cost + quota sizing> | <measure in shadow run, by YYYY-MM-DD> | <> | open |
| 2 | <one agent, no durable memory, no external writes in v0> | SKILL.md §2 defaults | <scope and approval design> | <confirm with user at outcome contract> | <> | open |
| 3 | <quality bar ≥__% on __ eval cases; latency p95 ≤__s> | <proposed from risk class> | <launch gate is meaningless> | <first eval run, date> | <> | open |

Delete example rows 1–3 once real rows exist. When a row turns `wrong`,
update the build sheet and any decision record that rested on it the same day.
