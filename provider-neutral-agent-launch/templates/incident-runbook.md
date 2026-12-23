# Runbook — <project> · owner <name> · backup <name>

Fill the header before launch. In an incident, use the exact commands here;
do not improvise a kill switch under pressure.

- Kill switch (stops writes + schedules, no deploy): `<exact flag/command>`
- Rollback (previous release): `<exact command>` · current release: `<id>`
- Fallback model/provider + trigger: <> · switch by: `<flag/command>`
- Dashboards: <cost/day, errors, p95 latency, eval pass, queue/DLQ links>
- Alerts go to: <person/channel> · provider status page: <URL>
- Secrets live in: <secret manager + path names only, never values here>

## First 5 minutes

1. Stop the harm: kill switch on if writes, spend, or data are at risk.
2. Say what is known: users affected <n>, since <time UTC>, symptom in one line.
3. Check in order: deploy/config change? provider status? cost spike? queue depth?
4. Pick one path below. Note every action with a timestamp in the incident note.

## Paths

| Symptom | First action | Then |
|---|---|---|
| Cost spike / runaway loop | Kill switch; lower per-run + per-day caps | Find the run/tenant in traces; cap steps/tokens; re-enable at lower cap |
| Provider 429 / 5xx / timeout | Confirm bounded retry + backoff is firing | Flip to fallback provider; watch eval pass + latency before flipping back |
| Bad output or wrong write | Kill switch for writes; keep reads up | Identify affected records; undo/compensate; approval payload review |
| Data leak / cross-tenant data | Kill switch; revoke exposed keys | Preserve logs; notify owner + affected users per policy; rotate secrets |
| Queue growing / runs not happening | Check worker + heartbeat alert | Drain or DLQ poison jobs; check missed-run policy; replay idempotently |
| Bad deploy / bad model | Rollback to previous release id | Re-run evals on the bad release offline before any re-deploy |

## Message to users (copy, fill, send)

```text
<Time UTC>: <service> is <down / degraded / paused for safety>.
Impact: <who, what does not work>. Your data: <safe / being checked>.
Next update by <time>. Workaround: <human fallback path, or "none yet">.
```

## Incident note (one per incident, keep with the run ledger)

```text
Date/time UTC: <>  Severity: <>  Owner: <>
Symptom + users affected: <>
Cause (proven, not guessed): <>
Actions taken, with times: <>
Data/cost impact: <>
Fixed by: <release id / config change>  Verified how: <>
```

## After: close the loop within 2 working days

- [ ] Production failure added as an eval case (`evals/cases.jsonl`) **before**
      the fix ships; regression suite green with it
- [ ] Assumption or decision that proved wrong updated the same day
- [ ] Alert that should have fired earlier added or fixed
- [ ] Kill switch / rollback steps above still exact; fix any step that was not
