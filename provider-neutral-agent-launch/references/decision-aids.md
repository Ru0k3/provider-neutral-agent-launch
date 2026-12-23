# Decision aids: cost, sizing, switch drill, exit plans

Read this when pricing a launch, sizing for volume/latency, proving provider
neutrality, or choosing a platform you may one day leave. Phase numbers (§)
refer to `SKILL.md`. Failure rows named below live in
`references/failure-modes.md`.

**Numbers rule:** every price, token count, and volume in the worked examples
is **illustrative** — round numbers chosen to show the arithmetic, not a quote
for any vendor. The illustrative rates sit inside the range on official
pricing pages checked 23 Dec 2026 (cheap tiers around $0.10 input / $0.50
output per 1M tokens; strong tiers around $2–4 / $10–20; flagships higher).
Before any real decision, re-verify the exact model price, cache/batch terms,
and limits on the provider's official page, and record source + checked date
in the build sheet (§5, §16). Never budget from this file.

## 1. Cost model

```text
cost/run  = Σ over model calls ( fresh_input_tokens × p_in
                               + cached_input_tokens × p_cache_read
                               + output_tokens × p_out )        # prices per token
          + tool/API fees per run
          + (host + DB + queue + storage per month) / runs per month

monthly   = cost/run × runs/day × 30 + fixed infra not already counted
effective = monthly × (1 + retry_rate)      # retries and repairs also spend
```

Rules that keep the model honest:

- Use **measured** token counts from a prototype run, at p50 and p95. Long-tail
  runs (more tool round-trips, longer outputs) cost more; price both (§7).
- Count **every** model call in a run — classify, route, draft, verify, repair —
  not just the final answer. Multi-agent runs multiply this line (§6).
- Cache and batch are separate prices, not discounts you assume: cache reads,
  cache writes, and batch rates each have their own terms and eligibility.
  Only count a saving you have seen on a real bill or usage report.
- Fixed infra is a step, not a slope: at 3× volume the host/DB tier may jump.
  State headroom at 3× volume against the ceiling before launch (§7).

### Worked example (illustrative)

One run makes 3 model calls. Token totals per run, measured-style round numbers:

| Tier (illustrative rate / 1M tokens) | Input | Output | Cost/run |
|---|---|---|---|
| Strong — $2.00 in / $10.00 out | 6,000 | 800 | 6,000×$2/1M + 800×$10/1M = **$0.0200** |
| Cheap — $0.10 in / $0.50 out | 2,000 | 200 | 2,000×$0.10/1M + 200×$0.50/1M = **$0.0003** |
| **Total model cost** | | | **$0.0203 / run** |

At an illustrative 200 runs/day: 6,000 runs/month × $0.0203 = **$121.80/month**
model cost. Add illustrative fixed host + DB of $25/month → **$146.80/month**.
Compare that with the ceiling in the outcome contract (§3), not with a feeling.

Sensitivity checks worth doing every time (same illustrative rates):

| Change | Result | What it tells you |
|---|---|---|
| p95 run uses 3× the tokens | ≈ $0.061/run | Cap per-run tokens/cost, or the tail sets the bill |
| Volume 3× (600 runs/day) | $365.40 model + fixed (re-price the tier) ≈ **$390/month** | Headroom, or the lack of it, before marketing finds out |
| 4,000 of the strong input tokens are cache reads at an illustrative $0.10/1M | $0.0127/run → **$76.20/month** model | A stable, cacheable prompt prefix is often the biggest lever (§11) |
| Volume 20 runs/day | $12.18 model + $25 fixed = **$37.18/month** | At low volume, fixed infra dominates — shrink the host, not the model |
| Volume 2,000 runs/day | **$1,218/month** model alone | At high volume, tiering/routing and batch eligibility dominate |

Levers, in usual order of impact: route easy calls to the cheap tier, make the
prompt prefix cacheable, cap output tokens, cut tool round-trips, retrieve
instead of stuffing context, batch non-urgent work. Re-run evals after each
lever — a cheaper run that fails the quality bar is not cheaper (§5, §13).
Then set the hard controls: per-run/per-user/per-day caps, provider spend
limit, alerts at 50/80/100%, automatic stop at 100% (§7). Without them this
whole section is a forecast, and cost blowup is a matter of time.

## 2. Latency and scale sizing

Size from the outcome contract (§3): runs/day, peak runs/minute, p50/p95
latency the user can tolerate. Two pieces of arithmetic do most of the work:

```text
concurrent runs ≈ arrival rate × run duration        (Little's law)
  illustrative: 60 runs/min arriving, 20 s average run
  → 1 run/s × 20 s = 20 runs in flight at once

tokens/minute   = runs/minute × tokens/run            (check vs provider TPM)
  illustrative: 60 × 9,000 tokens = 540,000 tokens/min
  → compare with the provider's TPM/RPM quota at your tier, with headroom
```

If either number exceeds a quota or a host limit, the fix is a queue with
backpressure and per-tenant fairness — not hoping peaks stay small (§14).
Load-test the spend path before real traffic does.

| Workload shape | Architecture that fits | Watch out for |
|---|---|---|
| Occasional internal use, latency flexible | One small service or scheduled job, scale-to-zero host, managed DB | Cold starts; free tiers that sleep (silent scheduled-job death) |
| Interactive chat, low volume | Streaming web service (SSE), one agent, direct API loop | Proxy buffering the stream; function time limits shorter than a run |
| Interactive, public or growing volume | Streaming service + queue for slow work, per-user rate/spend caps, cacheable prefix | Denial-of-wallet; one tenant starving others; 429 collapse at peak |
| Batch / non-urgent bulk work | Queue + workers, batch API where eligible, checkpointed progress | Paying interactive prices for work nobody is waiting on; no resume after failure |
| Long jobs (minutes+), human waits | Durable queue/workflow, run ledger, approval pause/resume (§10) | Holding one HTTP request open; double-send on retry without idempotency |
| Scheduled / recurring | Scheduler enqueues, worker runs, heartbeat + "no run" alert (§13) | Timezone and missed-run policy left implicit; overlap double-runs |
| Realtime voice / live session | Persistent process or a platform built for stateful connections; provider chosen for realtime support | This changes provider shortlist, latency budget, cost model, and evals — a conditional branch, not a default (§14) |
| Local / self-hosted model | Machine you control (or GPU host checked for exact card/region), same adapter contract | Assuming a small free CPU tier runs a useful model well; you own uptime and updates |

These are shapes, not thresholds: the right row is the one your measured
volume, latency bar, and quotas point to. When in doubt start one row smaller
with caps on, and let queue depth and p95 latency — not optimism — trigger
the move up.

## 3. Provider-switch drill: prove neutrality, do not claim it

Neutrality is proven by switching, on purpose, before you have to. Run this
drill at v0, after any adapter change, and before renewing a provider
commitment. It is the portability gate (§8) made concrete. The example app
(`examples/render-agent/app.py`) already switches by environment:
`PROVIDER` ∈ `mock | gemini | claude | ollama | openai_compatible`, model
pinned via `MODEL` or the provider's `*_MODEL` variable, key via that
provider's key variable (e.g. `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`),
`BASE_URL` for `ollama` /
`openai_compatible`. Your app should offer the same shape; if switching needs
a code edit outside the adapter, that edit is the lock-in to fix first.

1. **Freeze the baseline.** Record current provider, pinned model snapshot,
   prompt/tool-schema versions, and release id (§13). No other changes during
   the drill.
2. **Baseline on mock.** Run contract tests against the mock provider
   (in this repo: `python scripts/verify_provider_contracts.py` and the
   contract test suite). Green here proves your core speaks the neutral
   contract with no vendor in the loop.
3. **Baseline numbers on the current provider.** Run the full eval set
   (capability + regression, §13) and record: pass rate, p50/p95 latency,
   cost/run from real usage, error classes seen. This is the bar.
4. **Swap by environment only.** In staging, set `PROVIDER`, the pinned
   `*_MODEL`, and the new key (secret manager / host env, never in code or
   chat). Set `BASE_URL` if the target needs one. Change nothing else.
5. **Smoke the contract.** Health check, one `/run`, one streamed run, one
   structured-output case, one tool call, one refusal/error case. Same
   `AgentResult` shape, same typed errors, usage fields populated (§8).
6. **Run the same evals on the new provider.** Same cases, same graders,
   same trial count. Fill the comparison table below; do not cherry-pick
   cases the new provider happens to pass.
7. **Shadow, then canary.** Real inputs with no side effects, then a small
   slice of traffic with write tools flag-gated (§13). Watch error rate,
   p95 latency, cost/day, approval queue.
8. **Decide and record.** Pass = eval bar met, latency/cost inside the
   outcome contract, no new error class unhandled. Record both providers'
   numbers, prices with source + checked date, and the decision in the
   build sheet; set `portability: tested` only now (§16).
9. **Prove rollback.** Flip the environment back and smoke again. A switch
   you cannot reverse is a migration, not a drill. Keep the old key alive
   until the canary is clean, then rotate/revoke it if you are leaving.

| Measure | Current provider | Candidate | Bar (from §3) |
|---|---|---|---|
| Eval pass rate (capability / regression) | | | |
| p50 / p95 latency | | | |
| Cost/run (p50 / p95, from usage) | | | |
| Error classes (429, timeout, malformed, refusal) | | | |
| Code changed outside adapter? | — | must be **none** | none |

A failed drill is a good result: it names the exact lock-in (a vendor tool
object, a prompt trick, a schema keyword) while fixing it is still cheap.
Fix that one thing and re-run; do not lower the bar to pass.

## 4. Exit plan per platform class

Choose every platform as if you will leave it. For each class: what traps
you, what to keep portable from day one, and the exit move. Test the exit
for the classes you depend on most; an untested exit plan is a hope (§15).

| Platform class | What traps you | Keep portable | Exit move |
|---|---|---|---|
| Model API provider | Prompts tuned to one model, vendor tool/session objects, proprietary features, data already sent | Neutral contract + adapter (§8); prompts versioned in your repo; pinned snapshots; second provider drill-proven (§3 above) | Swap env behind the adapter, evals + shadow + canary, revoke old keys, confirm provider-side data deletion/retention terms |
| Managed agent runtime | Their session/memory/tool formats, sandbox and file state, pricing per seat/session | Your own run ledger and memory store; tools declared in your schemas; export path for transcripts/files checked before you need it | Rebuild the loop as a direct API loop (§6) behind the same contract; migrate state with a rehearsed, reversible step |
| Serverless / scale-to-zero host | Platform-specific triggers, env/config formats, function time/memory limits baked into design | Container or plain service entrypoint; config via environment; work that outlasts a request already in a queue | Deploy the same container/service on a PaaS or VPS; move triggers to a scheduler that enqueues |
| PaaS (managed app platform) | Add-on databases/queues with proprietary URLs, buildpacks, region limits, egress pricing | Standard Postgres/Redis protocols; Dockerfile in repo; backups exported outside the platform | Rebuild from the Dockerfile elsewhere, restore DB from your own backup, cut DNS over with rollback ready |
| VPS / self-hosted | Nothing proprietary — the trap is you: unpatched OS, no backups, one machine, knowledge in one head | Automated provisioning/config in repo, off-box backups with restore test, documented rebuild steps | Rebuild on a new box from repo + backup; if ops burden is the problem, exit upward to a PaaS instead |
| Managed database / vector store | Proprietary extensions, embeddings tied to one model, export limits, data gravity | Plain schema + migrations in repo; source documents kept outside the vector store so embeddings can be rebuilt; regular logical exports | Restore export into the new store, re-embed from source if the model changes, dual-read until counts and evals match |
| Queue / scheduler | Proprietary job formats, schedules only visible in a dashboard, missed-run behaviour you never specified | Job payloads are your own JSON with idempotency keys; schedules declared in repo; run ledger in your DB (§13) | Point the scheduler at the new queue, drain the old one, confirm heartbeat + ledger on the new path before deleting the old |
| Channel (chat app, email, voice platform) | Their message formats, approval UI limits, user identities, rate limits | Channel adapter at the edge; core speaks `AgentResult` + approval contract (§8, §10); user identity mapped to your own ids | Add the new channel beside the old, migrate users in slices, keep the old channel read-only until traffic is gone |

Two rules across all classes: **data gravity beats code** — code ports in
days, data with no export path ports never, so check export before import;
and **egress/contract costs are part of the price** — a cheap platform with
expensive exit is not cheap (§5 scorecard: portability/exit cost is scored,
not assumed).
