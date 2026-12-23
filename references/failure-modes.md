# Failure modes: warning signs, prevention, recovery

Read this when hardening a live agent, planning a launch gate, or writing a runbook.
It is a library, not a checklist to run top to bottom. Pick the rows your risk class
can actually hit, and wire each one to a signal a human will see.

Phase numbers (§) refer to `SKILL.md`. Prevention is cheapest in the phase named;
recovery is what to do when prevention already failed.

## How to use this library

Pick the rows your risk class can hit, name the signal a human will see for each, and wire the prevention into the phase named. The table is the library; the notes after it cover the rows that need more than a cell.

## The library

| Failure | Early warning sign | Prevention (phase) | Recovery move |
|---|---|---|---|
| **Vendor lock-in** — one provider's objects, prompts, or features spread through the core code | Vendor names outside the adapter; "we cannot test without the real API"; a swap estimate that keeps growing | Neutral contract + adapter isolation (§8); portability gate: contract tests + evals on a mock **and** a second provider or local model; list vendor-only features as lock-in in the build sheet (§5, §16) | Stop adding vendor features. Put the neutral contract in front of what exists, move vendor calls behind one adapter, then run the provider-switch drill (`references/decision-aids.md`). Label portability `untested` until the drill passes |
| **Cost blowup** — a loop, a viral post, or an attacker turns tokens into a large bill | Cost/day climbing faster than users; p95 cost/run far above p50; one tenant or endpoint dominates spend | Cost model with p50/p95 before launch (§7); per-run, per-user, per-day caps; provider-side spend limit; alerts at 50/80/100% of ceiling; no unauthenticated endpoint that spends money (§12) | Kill switch first, investigate second. Cap or disable the spending path, rotate keys if abuse is possible, then find the loop/tenant/endpoint from traces. Add the case to evals and lower caps before re-enabling |
| **Eval-free shipping** — "it worked in my test" replaces measured quality | No eval set, or one nobody runs; prompt/model edits merged with no pass-rate record; quality argued from demos | Minimum eval set before launch: 10 representative + 3 edge + 3 failure/abuse cases (§13); capability + regression suites; model/prompt change = new release through the same gate | Freeze changes. Turn recent real failures into eval cases, run them on the current build to get an honest baseline, and gate the next release on it. Roll back the last unmeasured change if users are being harmed |
| **Secret leak** — a key lands in git, logs, chat, a screenshot, or a client bundle | Secret-scanner alert; a key in a diff, log line, or error message; one shared key used everywhere | Secrets only in a secret manager or host env; `.env.example` holds names, never values; scoped per-environment keys; log redaction; scan in CI (§12) | Treat the key as compromised, not "probably fine": revoke/rotate it first, then scrub history and logs, check provider usage for abuse, and issue a narrower replacement. Deleting the commit alone does not un-leak a key |
| **Silent provider/model change** — a floating alias, deprecation, or provider-side update changes behaviour under you | Eval pass rate or output style shifts with no deploy on your side; latency/cost step-change; deprecation notice in an unread inbox | Pin exact model snapshot in config; subscribe to deprecation notices; record model + provider in every trace; treat any model change as a release with evals (§5, §13) | Compare traces before/after to confirm what changed. Pin back to the last known-good snapshot if available, or run evals on the new model and ship it deliberately. Never debug your own code for a day before checking this |
| **Approval bypass** — a write, send, or payment happens without a human approving that exact action | Approvals that say "approve?" without showing payload; retries that re-send; a tool marked read-only that actually writes | Approval bound to exact `tool + arguments + target + amount`, shown verbatim, with expiry; any payload change voids it; idempotency so resume/retry cannot double-send (§10) | Disable the write path (kill switch). Audit the run ledger for other unapproved effects, undo or compensate where possible, tell affected users plainly, then re-wire approval before re-enabling writes |
| **Memory poisoning** — false or malicious content enters long-term memory and steers future runs | Agent "remembers" things nobody told it; one user's facts appear in another's session; memory with no source or date | Untrusted content never writes durable memory directly; provenance + date on every item; consent, view/delete, expiry; tenant-scoped queries, tested (§11) | Quarantine memory: stop reads/writes, find the poisoned items by provenance, delete them and anything derived, then re-enable with the write path fixed. Check whether poisoned memory already caused external actions |
| **Prompt injection via tools** — web pages, tool output, or uploads carry instructions the agent obeys | Agent follows instructions found in fetched content; tool output quoted as if it were a system rule; unexpected tool calls after reading untrusted data | Tool/web output is data, never instructions; separate system/user/tool content; least-privilege tools and allowlists so a fooled model still cannot do much damage (§9, §12) | Treat as a security incident if any write happened: kill switch, audit tool calls in the window, rotate exposed credentials. Then add the payload (redacted) as an injection eval case and tighten tool permissions |
| **Silent scheduled-job death** — a cron/worker stops and nobody notices until the missing output matters | No heartbeat; "last run" older than the schedule; job exists but the host sleeps, the token expired, or the queue is stuck | Scheduled contract: explicit timezone, overlap + missed-run policy, heartbeat with a "no run" alert, run ledger per slot, dry-run before enabling (§13) | Check the ledger to find the last good slot. Fix the cause, decide catch-up-once vs skip per policy (do not blindly replay every missed slot), and confirm the next slot fires before closing the incident |
| **Rate-limit / 429 collapse** — retries amplify a limit into an outage, or one tenant starves the rest | Rising 429s; retry storms in traces; queue depth growing while throughput falls; quota near ceiling at normal volume | Know provider RPM/TPM at peak before launch (§14); bounded retry with backoff + jitter, then fallback model/provider; queue with backpressure; per-tenant fairness (§13) | Shed load: pause non-urgent work, switch to the fallback provider/model, and stop aggressive retries. Afterward, request quota headroom or re-tier; a limit hit at normal volume is a sizing bug, not bad luck |
| **Context rot** — long sessions fill with stale, duplicated, or low-value context and quality decays | Answers get worse the longer a session runs; instructions "forgotten"; input tokens per run creeping up; summaries contradicting sources | Token budget per context section; stable prefix first, current input last; summarise/compact long runs; drop lowest-value section first, never silently truncate instructions or the request (§11) | Start a fresh session from a checked summary rather than dragging the rotten one on. Then fix assembly: cap history, re-retrieve facts with sources, and add a long-session case to evals |
| **Demo-to-prod gap** — the demo works; real users, data, volume, and edge cases break it | Demo uses clean inputs, one user, no auth, no caps; no answer for "what if the provider is down / the input is huge / two users at once" | Outcome contract with volume, latency, cost, and risk class before architecture (§3); shadow → canary → full release; launch gate with writes off until every line is true (§13) | Shrink back to the last honest scope: internal users, writes off, caps tight. Close the specific gap that bit (auth, queue, evals, caps) and re-run the gate. Do not patch prod behaviour one user complaint at a time |

## Short notes

**Failures travel in packs.** Injection (row 8) becomes approval bypass (row 6)
if tools can write. A silent model change (row 5) looks like context rot (row 11)
until you check traces. A 429 collapse (row 10) becomes a cost blowup (row 2)
when retries multiply. When you fix one row, check its neighbours.

**The first move is almost always the same.** Stop the harm (kill switch, cap,
disable writes), then diagnose from traces and the run ledger, then fix, then
turn the failure into an eval case before the fix ships (§13, §17). Debugging
while the agent keeps spending, sending, or remembering is how a small incident
becomes a large one.

**A warning sign nobody sees is not a warning sign.** Each row you adopt needs
one named signal — an alert, a dashboard number, a ledger check — that reaches
a human who can act. If nobody will watch it, shrink scope (fewer writes,
tighter caps) to match the ops that actually exist (§17).

**Say the honest label.** Portability untested, evals absent, caps untested,
memory without provenance: write it in the build sheet as-is. Most rows above
start as a known gap that was described as done.
