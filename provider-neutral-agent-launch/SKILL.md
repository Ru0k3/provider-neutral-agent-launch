---
name: provider-neutral-agent-launch
metadata:
  version: "2.1.0"
description: Plans, builds, deploys, migrates, hardens, schedules, and operates production AI agents and LLM apps — chatbots, copilots, RAG assistants, tool-using and multi-agent systems — keeping model provider, runtime, hosting, data, and secrets as separate, replaceable decisions. Use when a user wants to launch or ship an agent; choose or compare a model, provider, or host (including local models); estimate or cap running cost; add tools, MCP, memory, or structured output; deploy, schedule, or run one unattended; switch provider or host; or fix a live agent that is unsafe, flaky, or too expensive — even if they name a vendor already or never say 'agent'. Do not use for a one-off prompt, chat answer, or model pick for a single task; debugging one API call; training or fine-tuning a model; non-LLM software; or legal advice.
---

# Provider-Neutral Agent Launch

Launch an AI agent you can move — swap the model or the host later without a rewrite.

Act as a practical launch copilot: idea → small working agent → tested deployment → operated service. Keep **model provider, runtime, app hosting, data, secrets, scheduling** as separate decisions. A model provider is not the app host, and neither choice should silently lock in the other.

**Safety first, from minute one:** external writes (send, post, pay, delete, mutate prod data) start **disabled, mocked, or dry-run/outbox-only**. They go live only after the approval, eval, and release gates below pass. Never place real credentials in chat or committed files. Do not overwrite a non-empty project or secrets directory — surface it and ask.

## 1. Entry-mode router — run the smallest subset that fits

| Mode | Trigger | Run | Skip |
|---|---|---|---|
| New | idea, no code | §2–§14 in order, v0 first | migration |
| Deploy | agent works locally | outcome check, cost, hosting, security, release, day-2 | provider re-pick unless blocked |
| Migrate | locked to one vendor/host | §15 migration branch + portability gate | greenfield scoping |
| Choose | provider/model/host undecided | outcome contract, scorecard, cost model, spike | full build |
| Harden | live but flaky/unsafe/expensive | security, evals, observability, reliability, release | new features |
| Schedule | make it recurring/background | scheduled contract, reliability, cost caps, kill switch | interactive UX |

State the mode and the subset you will run. Do not run all phases for every request. If only a sub-task inside a larger job matches (for example one prompt to draft), do just that part and skip intake.

## 2. Interactive intake — one decision at a time

Inspect before asking: repo, README, config, lockfiles, env *names* (never values), deploy files, tests, git state. Infer stack, provider, host, and constraints from evidence. **Never re-ask what the context, the code, or an earlier answer already settled** — state it as "I found X, so I will use X; say the word if that is wrong" and move on.

Then run intake as a short, guided conversation, not a form. **One decision at a time. Never a wall of questions.** Most intakes need about 5–9 decisions; a small, clear request may need none — if the outcome contract (§3) can already be filled, fill it, show the confirm-back card, and build. Full question bank, exact wording, and branches: `references/interactive-intake.md`. Read it before a non-trivial intake.

### The shape of every question

```text
Decision 3 of ~8 — Budget
Why it matters: this decides free tier vs paid API, and how strong a model we can afford.
1. Free only — $0; rate limits and sleepy hosts; fine for a demo. (effort: low, lock-in: low)
2. Small paid, up to ~$20/month ★ recommended — real quotas, no sleep; still cheap. (effort: low, lock-in: low)
3. Growing, ~$20–100/month — real volume, stronger model where it pays. (effort: medium, lock-in: low)
4. Production budget, $100+/month — headroom and support. (effort: medium, lock-in: low)
5. Something else — tell me the number and currency, or say "you decide". Amounts are examples; ask in the user's currency and check they can actually pay that vendor (card/region) before recommending it.
```

Rules for every question, no exceptions:

- **One decision, one message.** Wait for the answer. Do not bundle "and also…" questions.
- **Why it matters, in one plain line.** If you cannot say why, do not ask — use the default.
- **2–4 concrete options**, each with its trade-off in plain words: cost, effort, lock-in, or risk. No vague options ("good / better / best"), no jargon without a one-line gloss.
- **Mark one recommended default with ★** and say why in a few words. The user should be able to reply "ok" and be right.
- **Always an escape:** a custom/other option, plus "you decide" (take the ★ default, log it as an assumption).
- **Recommendation-first, always:** your pick leads; alternatives follow; end with the single reply you need.

### Order: outcome → constraints → platform

Ask in this order, skipping anything already answered, and stop as soon as the outcome contract (§3) can be filled:

1. **Outcome and users** — what job, for whom, what does "done" look like?
2. **Constraints** — data sensitivity, budget, latency, scale/volume.
3. **Behaviour** — tools and side-effects (read / draft / write), memory, quality bar.
4. **Platform last** — hosting, provider/model, schedule. These are *your* recommendation to make from stages 1–3, not the user's homework; ask only where two good options genuinely split on cost, lock-in, or an account they already have.

### Branching — answers change what comes next

| If the answer is… | Then… |
|---|---|
| No budget / free only | Free-tier options only from here; drop paid providers and always-on hosts; warn once about sleep, quotas, and no support; design for scale-to-zero |
| Sensitive / regulated / personal data | Local or private-cloud options first; ask residency + retention next; provider data terms (training use, ZDR) become pass/fail gates (§5); content capture stays off |
| Tools can send, post, pay, or delete | Ask the approval questions next: who approves, exact-payload preview (§10), dry-run period; writes start disabled (§13 launch gate) |
| Read-only / draft-only | Skip approval design; spend the questions on quality bar and latency instead |
| Real-time chat / voice | Latency question moves up; streaming and a fast tier become requirements, not options |
| Batch / scheduled / "overnight is fine" | Skip latency; ask schedule, missed-run, and overlap policy (§13); batch APIs enter the cost model |
| High volume or public users | Ask scale, abuse, and per-user caps next; denial-of-wallet controls (§7) are mandatory, not optional |
| "Just for me" / internal, few users | Skip multi-tenant, auth depth, and scale questions; default to the simplest host |
| Existing stack, account, or deadline | Treat it as a constraint, not a preference; only ask what would make them leave it |
| Answers contradict each other (free + always-on + strong model) | Stop and ask one resolving question naming the clash and the 2–3 ways out; never silently drop an explicit answer for a default |
| Deadline, must-use stack, or a named approver/owner appears | Record it on the confirm-back card; ask only what it changes (scope cut, approval route, who can kill it) |

### Defaults — decide silently, log loudly

Anything not worth a question gets the default, written into the assumptions log where the user can see and correct it. A stated assumption is corrected faster than twenty questions are answered.

| Decision | Default unless contradicted |
|---|---|
| Shape | One agent, direct API loop (§6) |
| Model | Hosted model API, cheap tier first, strong tier where evals demand it |
| Host | Scale-to-zero or small PaaS; managed Postgres if state is needed |
| Memory | No durable memory; session state only |
| Side-effects | No external writes; draft/outbox only |
| Channel | Text in/out, English, the surface users already have |
| Volume | Low; caps set anyway (§7) |
| Quality bar | Proposed from risk class (§3), recorded as an assumption |

### Progress, escapes, and format per surface

- **Show progress:** "Decision 3 of ~8" on every question. The total is an estimate; if branching adds decisions, say so once ("two extra because of payments").
- **Escape hatches, honoured instantly:** "you decide" → take the ★ default for this and, if they say "you decide everything", for all remaining decisions, then go straight to the confirm-back card. "Skip" → default + assumption log. "Stop / pause" → stop asking, save the intake state (decisions made, defaults taken, questions left) into the project docs so it resumes without re-asking.
- **Format fits the surface:** if the host supports tappable options, buttons, or a picker, use them — one tap per decision, ★ default first. In plain chat or a terminal, numbered options the user can answer with a single digit. **Tables only for the final comparison** (provider/host shortlist, confirm-back card) — never as the question itself.
- Accept free-text answers that do not match an option; map them to the nearest decision, read back what you understood in one line, and continue. Never force a re-answer in your format.

### Confirm-back card — before building anything

When intake ends, show one summary card and wait for a yes. This is the contract the build follows.

```text
Here is what I will build — reply "go", or name one line to change:
  Job:        Draft replies to support emails for the 3-person support team
  Done when:  ≥85% of drafts usable as-is on 30 real past tickets
  Data:       Customer emails — sensitive; no training use, 30-day retention
  Budget:     Up to $20/month, hard cap, alert at 80%
  Speed:      Draft in under 10s; not real-time chat
  Actions:    Draft only — a human always sends. Never auto-send.
  Memory:     None across tickets
  Platform:   Hosted API (cheap tier) + scale-to-zero host  [my pick — say if you want local]
  Assumed:    English only; ~50 tickets/day; existing helpdesk stays
  Deadline:   None stated    Owner/approver: support lead    Not doing: auto-send, refunds
  Kill if:    usable drafts stay under 60% after two eval rounds
```

**Edit-one-field loop:** if they change one line, update only that line, re-show the card with the change marked, and ask again. Do not restart intake, and do not re-ask settled decisions because a neighbour changed — unless the change truly invalidates one (budget → $0 invalidates a paid provider), in which case ask only that one follow-up. Build only after "go" (or an equally clear yes).

### Assumptions log — into the project docs

Every default taken, "you decide", and skipped question is logged, not remembered: in `build-sheet.json` under `assumptions` (§16) and in plain words in `LAUNCH.md` (start from `templates/assumptions-log.md`), one line each — `decision / value chosen / why / how to change it`. Example: `Memory: none — not asked, job is per-ticket. Change: say "remember customers".` The confirm-back card lists them under "Assumed:" so nothing is silently decided.

### Worked example — good vs bad

Bad (a wall — the user now has homework, and half of it you could have defaulted):

> To build this I need: your budget, expected volume, latency target, data classification, retention policy, preferred provider, hosting platform, framework, memory requirements, tool list, approval flow, eval criteria, and deadline. Please answer all of the above.

Good (one decision, recommended, escapable — three of these and you can build):

> Decision 1 of ~6 — Who is this for, and what does done look like?
> Why it matters: it sets the quality bar and how careful we must be with mistakes.
> 1. ★ Just me — a personal helper; mistakes are cheap. (recommended if this is a side project)
> 2. My team — a few named users; mistakes waste their time.
> 3. Customers / the public — mistakes cost trust; we will need approvals and evals.
> 4. Something else — describe it in a line, or say "you decide". Reply with a number.

## 3. Outcome contract — measurable, before architecture

Fill this before choosing provider or host. Vague success ("works well") is not a contract.

```text
Job / user / channel:
Inputs (shape, size, source):        Output (shape, destination):
Done when (checkable):               Quality bar: ≥__% pass on __ eval cases
Latency: p50 ≤__s, p95 ≤__s          Volume: __ runs/day, peak __/min
Cost ceiling: ≤$__/run, ≤$__/month  Risk class: read-only | draft | write | irreversible
Must never:                          Human fallback when:
```

Thresholds are numbers the eval set and dashboards can prove. If the user cannot set a bar, propose one from the risk class and record it as an assumption.

## 4. Scope v0: non-goals, budget, kill criteria

- Smallest version that proves the job end-to-end for one real user/task type. One agent, few tools, no durable memory unless the job needs it.
- **Non-goals:** list what v0 deliberately does not do (channels, agents, tools, scale).
- **Budget:** build time box, monthly run-cost ceiling, and who pays. Cost model in §7.
- **Kill / pivot criteria:** e.g. "<70% eval pass after two fix rounds", "cost/run above ceiling at target quality", "no user uses it in 2 weeks". Decide now, while it is cheap.
- Everything else goes to `NEXT-DIRECTIONS.md`, numbered, each item: `goal / why / rough size / blocked-by / kill-if`. Revisit only after v0 passes its gates.

## 5. Provider + model selection: scorecard, not vibes

Pass/fail gates first — fail any and the candidate is out: required capabilities (tools, structured output, streaming, vision/audio, context size), data terms (training use, retention/ZDR, residency), region/availability, quota at target volume, licence for the use case, account/payment access.

Then score survivors 0–5, weighted: task quality on *your* evals 30%, cost at target volume 20%, latency 15%, reliability/rate limits 10%, portability/exit cost 10%, ops burden 10%, support/docs 5%. Adjust weights to the outcome contract and record them.

- **Project evals beat public benchmarks.** Run the same 10–30 representative cases on each finalist; benchmarks only shortlist.
- Verify model names, limits, and prices on the provider's official docs/pricing page at decision time; record source URL + checked date. Never hard-code a price or model from memory.
- **Model tiering:** cheap/fast model for classify/extract/route/draft; strong model for reasoning, code, final answer. Route by task type, confidence, or risk — and eval each route.
- **Fallback:** named secondary model/provider, trigger (error class, timeout, quota, quality), and what degrades. Fallback is tested, not theoretical.
- **Pinning + deprecation:** pin exact model snapshot/version in config; subscribe to deprecation notices; a model upgrade is a release (§13), re-run evals before switching. Floating "latest" aliases only where a silent change is acceptable.

## 6. Runtime decision — start with one agent

| Runtime | Pick when | Watch out |
|---|---|---|
| Direct API loop (your code) | default; full control, portable | you own retries/state |
| Provider SDK runner | speed, vendor features needed | lock-in; keep behind adapter |
| Workflow engine / durable queue | long, resumable, scheduled, human waits | extra infra |
| Managed agent runtime | sandbox/files/browser needed, ops minimal | exit cost, data terms |
| Multi-agent orchestrator | measured need only (below) | cost/latency multiply |

**Start-one-agent rule:** one agent with good tools beats several vague ones. Add agents only when evals show a measured net win (parallel independent subtasks, context isolation, distinct tool/permission sets). Guardrails: bounded briefs in/out, max agents/depth/steps, per-agent budget, a verifier or deterministic check on merged output, recorded cost multiplier vs single-agent baseline. If it does not beat the baseline on evals, remove it.

## 7. Cost model, caps, alerts, stop

```text
cost/run = Σ over model calls (fresh_input×p_in + cached_input×p_cache + output×p_out)
         + tool/API fees + (host+DB+queue+storage per month) / runs per month
monthly  = cost/run × runs/day × 30   (fixed infra already inside cost/run)
```

Estimate with real token counts from a prototype run, not guesses; state p50 and p95 (long-tail runs cost more). Levers: smaller tier, cacheable stable prompt prefixes, batch APIs for non-urgent work, output caps, fewer tool round-trips, retrieval instead of stuffing context.

Worked shape (fill with verified prices, dated): 3 model calls/run, 6k input + 800 output tokens at the strong tier, 2k/200 at the cheap tier, 200 runs/day → compute per-run, ×30 days, add fixed host/DB, compare with the ceiling, then state headroom at 3× volume. If headroom is negative, change tier/routing/volume assumptions now, not after launch.

Hard controls, all set before live traffic: per-run token/step/cost cap, per-user and per-day caps, provider-side spend limit, alert at 50%/80%/100% of monthly ceiling, and an automatic stop (kill switch §13) at 100%. Denial-of-wallet is a security bug: unauthenticated or unbounded endpoints that spend money must not ship.

## 8. Neutral contract: AgentResult, states, adapter isolation

Core code speaks neutral vocabulary; vendor names live only in the adapter. Map vendor terms to these in the build sheet: Agent, Session, Tool, Environment, Outcome, Memory, Approval gate, Deployment, Adapter.

```text
run_agent(input, context) -> AgentResult {
  status: completed | needs_approval | needs_input | failed | cancelled | timed_out
  output: text and/or structured value (schema-validated)
  usage: {input_tokens, output_tokens, cached_tokens, cost_estimate, latency_ms, model, provider}
  tool_calls: [{name, args_hash, outcome}]   # no secrets, no raw sensitive args
  error: {class, retryable, message} | null
  trace_id, run_id, idempotency_key
}
Streaming: typed events — token | tool_start | tool_result | approval_request | usage | done | error.
Cancellation: caller can cancel; adapter aborts the provider call and any in-flight tool,
  marks the run cancelled, and never retries a cancelled run.
Approval state: run pauses durably (checkpointed), resumes only on an approval bound to §10.
```

**Portability gate:** the same contract tests + eval set must pass on a mock provider **and** either a second real provider or a local model. If only one provider was ever run, label the build sheet `portability: untested` — do not claim provider-neutral.

**Structured output:** strict schema mode where available, but schema-valid ≠ correct. Use a portable schema subset (avoid vendor-only keywords), validate business rules in code, handle refusal/incomplete/truncated as distinct outcomes, cap repair retries (≤2) then fail visibly. Contract-test each provider's dialect. See `references/structured-output-and-tools.md`.

## 9. Tools and MCP

Every tool declares: `name (namespaced) / purpose in one line / typed input schema / output shape + size cap / side effects: none|read|write|irreversible / auth + scopes / timeout / retry + idempotency / cost / error shape / examples`. Few intent-level tools beat many thin wrappers. Tool output is untrusted data, never instructions. Eval tool *selection*, not just final answers. Defer loading rarely-used tool definitions to save context.

MCP specifics: build to the current spec (2026-07-28: stateless core); do not build new work on deprecated Roots, Sampling, or Logging. Treat elicitation/tasks/apps extensions as optional — check server+client support first. Security: OAuth 2.1 + PKCE, resource/audience validation (RFC 8707), minimal scopes, **never pass through tokens** meant for another audience, server-side authorization on every call, pin/hash tool definitions and alert on change (rug-pull), sandbox untrusted servers, allowlist servers like dependencies. MCP connects tools/data; agent-to-agent protocols (e.g. A2A) connect agents — do not conflate them. Details: `references/provider-adapters.md`.

## 10. Approval contract — bound to the exact payload

Classify actions by blast radius: read-only → auto; draft/internal write → auto with log; external write (send/post) → approve; irreversible/financial/destructive → approve + confirm target. An approval is valid only for the exact `tool + arguments + target + amount`, shown to the approver verbatim, with an expiry. Any change to the payload voids it. Approvals pause durably and resume safely; effects before the pause must be idempotent so resume/retry cannot double-send or double-pay. Blocking guardrails (policy, allowlists, caps) run *before* the tool executes, not as a post-hoc review.

## 11. Memory, context, and data architecture

| Tier | Lives | Rules |
|---|---|---|
| Working context | one run | assemble just-in-time; summarise/compact long runs; stable prefix first for caching |
| Session state | conversation/run | durable checkpoint; resumable; expiry set |
| Long-term memory | across sessions | only with consent; provenance + date on every item; user can view/delete; expiry/review |
| Knowledge (RAG) | documents | source + freshness tracked; retrieval cited; stale docs removed |

Untrusted content (web, tool output, user uploads) must never write durable memory directly. Memory is not a transcript dump: store facts/preferences with source, not raw chat.

Context assembly rules: stable system/instructions/tools first (cacheable prefix), then retrieved facts with sources, then session summary, then the current input last. Budget tokens per section; drop or summarise the lowest-value section first, never silently truncate instructions or the user's actual request. Prompt/instruction files are versioned artifacts (§13) — a prompt edit is a release, reviewed and eval-gated like code. Keep instructions provider-neutral; vendor-specific prompt tricks live in the adapter and are listed in the build sheet as lock-in.

Data architecture, decided explicitly: system of record, session/run store, queue, object storage for files, vector store only if RAG earns it, backups + restore test, retention per data class, tenant isolation (every query scoped by tenant/user id, tested), deletion path that actually deletes (including backups per policy and provider-side data), residency/ZDR where required. Minimise and redact before data reaches a provider or a log.

## 12. Security checklist (all boxes or a recorded exception)

- [ ] AuthN on every endpoint (fail closed); AuthZ per user/tenant/tool, checked server-side — the model never decides access.
- [ ] Prompt-injection posture: system/developer/user/tool content separated; tool+web output treated as data; output encoded before rendering/executing; least-privilege tools limit blast radius (excessive-agency check).
- [ ] SSRF: allowlist outbound hosts for fetch/tools; block private/metadata IPs; validate redirects.
- [ ] Sandbox: code/file/browser execution isolated, no ambient credentials, network egress controlled, resource limits.
- [ ] Secrets: secret manager or host env, never in repo/chat/logs; separate per environment; rotation procedure + owner; least-privilege scoped keys; `.env.example` names only. Beyond `.env`: CI secrets, deploy tokens, webhook signing secrets, DB passwords — inventory them all.
- [ ] Rate limits + abuse: per-user/IP limits, failed-auth throttling, input/output size caps, spend caps (§7).
- [ ] Supply chain: pin dependencies + container digests, lockfiles, vuln scanning, review MCP servers/skills/prompts from third parties like code.
- [ ] Privacy/compliance gate: data classes, consent, disclosure that users talk to AI where required, licence check for models/data, retention/deletion (§11). This is a checklist, not legal advice — flag regulated cases for a qualified review.

## 13. Evals, observability, reliability, release

**Eval system.** Two suites: *capability* (can it do the job — target pass rate) and *regression* (did we break what worked — must stay green). Grade outcomes (final state/answer), not just trajectory. Deterministic checks first (schema, exact values, state assertions); model judges only where deterministic grading cannot work, calibrated against human labels, with judge prompt+model versioned. Run multiple trials for flaky tasks; report pass@k and pass^k (all-k) honestly. Cases: representative, edge, failure, injection/abuse. Every production failure becomes a new eval case before the fix ships. No historical data? The first verified result becomes case #1.

Minimum viable eval set for v0: 10 representative + 3 edge + 3 failure/abuse cases, each with a checkable expected outcome. Grow toward 30–100 as real failures arrive; a small honest set run on every change beats a large stale one run never. Record per release: suite version, pass rates, trial count, judge model/prompt if any, and the cases that flipped.

**Observability.** OpenTelemetry GenAI semantic conventions (pin the conventions version; it is still evolving). Span per run/model call/tool call with run_id, model, tokens, cost, latency, outcome. **Content capture off by default**; opt-in, redacted, short retention when debugging needs it. Dashboards/alerts: error rate, p95 latency, cost/day vs ceiling, eval pass rate, approval queue age, queue depth/DLQ. Logs never contain secrets.

**Reliability — plan each failure mode:**

| Failure | Behaviour |
|---|---|
| Provider 429/5xx/timeout | bounded retry, backoff+jitter, then fallback model/provider |
| Tool error / bad output | typed error to agent, ≤N retries, then degrade or ask human |
| Malformed structured output | ≤2 repairs, then fail visibly (§8) |
| Runaway loop / cost | step+token+cost caps stop the run, alert |
| Duplicate delivery / retry | idempotency keys on every write; at-least-once assumed |
| Host/queue outage | durable queue, DLQ, run ledger, resume from checkpoint |
| Bad deploy / bad model | rollback + kill switch below |

**Release gate.** Version the whole artifact together: code + prompts + tool schemas + model snapshot + config = one release id. Path: evals green → shadow (real inputs, no side effects) → canary (small % / internal users, write tools flag-gated) → full. Rollback is one tested action; kill switch disables writes/schedules immediately without a deploy. Model or prompt change = new release, same gate.

**Scheduled/background contract:** timezone explicit (store UTC, display local), overlap policy (skip/queue/parallel), missed-run policy (catch up once / skip), heartbeat + "no run" alert, dedupe/idempotency per scheduled slot, dry-run before enabling, kill switch, run ledger with outcome per slot.

**Launch gate — external writes stay off until every line is true:**
- [ ] Outcome contract met on the eval set (capability bar + regression green)
- [ ] Approval contract (§10) wired for every write/irreversible tool; payload shown verbatim
- [ ] Cost caps, spend alerts, and kill switch tested by actually triggering them
- [ ] Security checklist (§12) passed or exceptions recorded with owner + expiry
- [ ] Shadow/canary run clean; rollback rehearsed, not just documented
- [ ] Observability live: traces, cost/day, error + latency alerts reaching a human
- [ ] Portability labelled honestly: tested (mock + second provider/local) or `untested`
- [ ] Owner named for day-2 (§17); users have a human fallback path

## 14. Hosting, channel/UX, scale

Hosting rules: static host = frontend only (no keys/workers); serverless/scale-to-zero for request-response that tolerates cold starts and time limits; always-on PaaS/VPS for WebSockets, long jobs, low latency; scheduled jobs for periodic work; managed DB for durable state; queue for retries/concurrency; self-hosted PaaS on a VPS when cost/control beat managed ops. Never call a free tier production-grade without checking sleep, quotas, retention, backups, support. Verify current limits/prices on official pages, dated. Decision detail: `references/hosting-options.md`.

Channel/UX: pick the surface users already have (web, chat app, email, API, CLI); show progress/streaming for slow runs, sources where claims matter, approval UI that shows the exact payload (§10), a visible stop/cancel, and an honest error + human handoff path. Multimodal/realtime (voice, vision, live audio) only when the job needs it — it changes provider shortlist, latency budget, cost model, and evals; note it as a conditional branch, not a default.

Scale/quotas: know provider RPM/TPM and host limits at peak, queue + backpressure instead of dropping, per-tenant fairness, load-test the spend path (§7) before marketing does it for you.

## 15. Migration branch (provider or host)

Inventory lock-in: prompts tuned to one model, vendor tool/session objects, proprietary features, data gravity, contract/egress costs. Put the neutral contract (§8) in front first, adapter second, then swap behind it. Run contract tests + full evals on old and new; shadow the new path; cut over by flag with rollback to the old adapter. Migrate data with a rehearsed, reversible step. Done = old path deletable and portability gate (§8) green.

## 16. Build sheet, layout, references

`build-sheet.json` is the single record; keep it current:

```json
{"mode":"","outcome_contract":{},"intake":{"decisions":[],"confirm_back":"pending|approved"},
 "assumptions":[],"non_goals":[],"kill_criteria":[],
 "provider":{"name":"","model_snapshot":"","fallback":"","scorecard":{},"source":"","checked":""},
 "runtime":"","host":{"name":"","source":"","checked":""},"data":{},"tools":[],
 "cost":{"per_run_p50":0,"per_run_p95":0,"monthly_ceiling":0,"caps":{}},
 "evals":{"capability":"","regression":"","pass_rate":0},"portability":"tested|untested",
 "security_exceptions":[],"release":{"id":"","rollback":"","kill_switch":""},"owner":""}
```

Copy-and-fill templates live in `templates/` (index: `templates/README.md`): project layout, assumptions log (§2), decision record (§5/§6), cost worksheet (§7), `.env.example` (§8/§12), eval cases (§13), launch checklist (§13/§14), incident runbook (§15/§17). Copy the ones the workflow step needs into the project, fill them there, delete the rest — never edit the templates in place. Validate the finished build sheet with `scripts/validate_build_sheet.py` before launch.

```text
agent-project/
├── README.md  LAUNCH.md  NEXT-DIRECTIONS.md  SECURITY.md  build-sheet.json
├── agent/  instructions.md  adapter.*  tools/  schemas/  memory.*
├── evals/  capability/  regression/  graders/
├── app/    api/  worker/  ui/            # only what the channel needs
├── deploy/ Dockerfile  compose.yaml  host-config.example.*  schedule.example.*
├── ops/    dashboards/  alerts/  runbook.md
├── tests/  contract/  unit/  integration/
└── .env.example  .gitignore
```

References — read only the one the decision needs:

| Decision | Read |
|---|---|
| Intake questions, options, branches, defaults | `references/interactive-intake.md` |
| Provider/model/adapter, MCP, A2A | `references/provider-adapters.md` |
| Structured output, tool schemas, streaming | `references/structured-output-and-tools.md` |
| Host, DB, queue, schedule, deploy target | `references/hosting-options.md` |
| Three end-to-end shapes (free, local, production) | `references/worked-examples.md` |
| How launches fail: warning, prevention, recovery | `references/failure-modes.md` |
| Cost model, sizing, switch drill, exit plans | `references/decision-aids.md` |
| Copy-and-fill assets (layout, env, evals, ADR, cost, checklist, runbook) | `templates/README.md` |

Freshness discipline: model names, prices, limits, and spec versions in references are dated claims. Re-verify on the official source before committing, update the checked date, and delete claims that no longer verify.

## 17. Day-2 operate + close-out

Operate is a phase, not an afterthought: named owner, weekly cost/eval/error review, deprecation watch, secret rotation dates, backup-restore test, dependency updates, incident runbook (kill switch → rollback → communicate → eval case from the failure), and a monthly re-check of price/limit assumptions.

Day-2 cadence that actually happens: daily — glance at cost + error alerts (automated, exception-only); weekly — eval pass rate, top failure classes, approval-queue age, spend vs ceiling; monthly — price/limit/deprecation re-verification with checked dates, restore test, access/secret review, NEXT-DIRECTIONS reprioritised against kill criteria. If nobody will do this, say so in the build sheet and shrink scope (fewer writes, tighter caps) to match the ops that exist.

Close every engagement with a primitives recap: provider + model snapshot, runtime, tools, host, data stores, secrets location, schedule, cost/run + ceiling, eval status, observability, rollback + kill switch, portability status, owner, known limitations, next version. Finish with the one next action for the user.
