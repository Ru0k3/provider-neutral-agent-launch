# Launch checklist — <project> · release <id> · date <YYYY-MM-DD>

External writes (send, post, pay, delete, mutate prod data) stay **off**
until every box is checked with evidence, or an exception is recorded with
owner + expiry. "Done" without a link, number, or test result is not done.

Release = code + prompts + tool schemas + model snapshot + config, one id:
`<release-id>`. Model or prompt change = new release, same checklist.

## Outcome and evals (§3, §13)
- [ ] Outcome contract met: capability pass <__%> ≥ bar <__%> on suite v<__>,
      regression green, trials <n>, cases that flipped: <list/link>
- [ ] Eval set covers representative + edge + failure/injection cases
- [ ] Portability labelled honestly: tested (mock + <second/local>) | untested

## Safety and approvals (§10, §12)
- [ ] Every write/irreversible tool needs approval bound to exact
      tool + arguments + target + amount, shown verbatim, with expiry
- [ ] AuthN on every endpoint (fail closed); AuthZ per user/tenant/tool,
      server-side; tenant isolation tested
- [ ] Tool/web output treated as data, never instructions; output encoded
- [ ] SSRF allowlist; private/metadata IPs blocked; redirects validated
- [ ] Secrets in host secret manager only; `.env.example` has names, no values;
      rotation owner + date: <>
- [ ] Rate limits, input/output caps, failed-auth throttling on
- [ ] Dependencies pinned; vuln scan clean or exceptions recorded
- [ ] Data: retention <>, deletion path tested, AI disclosure where required

## Cost (§7)
- [ ] Worksheet current (prices verified <date>); p95 cost/run $<> ≤ ceiling
- [ ] Per-run / per-user / per-day caps + provider spend limit set
- [ ] Alerts 50/80/100% reach <person>; automatic stop tested by triggering it

## Release path (§13)
- [ ] Shadow run clean (real inputs, no side effects): <dates, result>
- [ ] Canary: <__% / internal users>, write tools flag-gated, clean for <period>
- [ ] Rollback rehearsed (one action: <exact command/flag>), not just written
- [ ] Kill switch tested: disables writes/schedules without a deploy

## Operate (§13, §17)
- [ ] Traces, cost/day, error + p95 latency alerts live and reaching <person>
- [ ] Runbook filled (`ops/runbook.md`), owner named: <>
- [ ] Backup taken and restore tested: <date>
- [ ] Users have a human fallback: <path>
- [ ] Scheduled runs (if any): timezone, overlap + missed-run policy,
      heartbeat/no-run alert, idempotent per slot, dry-run done

## Exceptions
| Box skipped | Risk accepted | Owner | Expires |
|---|---|---|---|
| <> | <> | <> | <YYYY-MM-DD> |

## Sign-off
Go / no-go: <> · decided by <> · date <> · first review date <>
