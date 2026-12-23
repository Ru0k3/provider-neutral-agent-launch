# Interactive intake — the question bank


Read when: running intake for a new agent; the full 12-decision question bank behind SKILL.md §2.
How to ask the user what to build, one decision at a time, so intake feels like a short guided
conversation and not a form to fill in. This file is the detail behind §2 of `SKILL.md`: the exact
questions, the options to offer, the trade-off to say out loud, the recommended default, and where
each answer branches next.

Plain rule first: **inspect before asking, ask only what blocks a decision, and never re-ask what
the context already answered.** If the repo, the config, or the user's first message settles a
decision, state it ("I found X, so I will use X — say the word if that is wrong") and move on.
If the outcome contract can already be filled, skip intake, show the confirm-back card, and build.

## The protocol, in one page

1. **One decision at a time.** One question per message. Wait for the answer. Never a wall of
   questions, never "and also…" bundled in.
2. **Every question has the same shape:**
   - a progress line — `Decision 3 of ~8 — Budget` (the total is an honest estimate);
   - one plain line: why this decision matters;
   - 2–4 concrete options, each with its trade-off in plain words (cost, effort, lock-in, risk);
   - one option marked ★ as the recommended default, with a few words on why;
   - an escape: a custom/other option, and "you decide" (take the ★, log it as an assumption).
3. **Order is progressive:** outcome and users first, then constraints (data, budget, latency,
   scale), then behaviour (tools, memory, quality bar), and platform (hosting, provider, schedule)
   last. Platform is your recommendation to make from the earlier answers, not the user's homework.
4. **Answers branch.** A "no budget" answer removes paid options from every later question. A
   "sensitive data" answer moves local/private options to the front. A "it can send/pay/delete"
   answer adds the approval questions. Do not ask questions an earlier answer already made moot.
5. **Defaults are decided silently and logged loudly.** Anything not worth a question gets the
   default from the table in `SKILL.md` §2, written into the assumptions log (below) where the
   user can see and correct it.
6. **Confirm back before building.** One summary card, an edit-one-field loop, and a clear "go"
   before any code. See "Confirm-back card" below.
7. **Escapes are honoured instantly:** "you decide" (this one, or everything), "skip" (default +
   log), "stop / pause" (save intake state to the project docs and resume later without re-asking).

### Format per surface

| Surface | Format |
|---|---|
| Host supports tappable options, buttons, or a picker | Use them. One tap per decision, ★ default first, "Something else" last |
| Plain chat, terminal, or email thread | Numbered options the user can answer with one digit, or a short free-text line |
| Final provider/host comparison, confirm-back card | A table or card is fine here — and only here. Never present a question itself as a table |

Accept free-text answers that match no option. Map the answer to the nearest decision, read back
what you understood in one line ("Got it — team use, mistakes are annoying but not costly"), and
continue. Never make the user re-answer in your format.

### Which decisions each entry mode needs

| Mode (`SKILL.md` §1) | Ask | Skip |
|---|---|---|
| New | Outcome, users, data, budget, then branch | — |
| Deploy | Users, budget, scale, schedule if any | Outcome (it works), provider unless blocked |
| Migrate | Outcome check, data, budget, what must not break | Greenfield scoping; ask what they are leaving and why |
| Choose | Outcome, data, budget, latency, scale | Hosting detail until the shortlist exists |
| Harden | What is failing, eval bar, budget ceiling | New-feature questions |
| Schedule | Schedule, side-effects/approval, budget, missed-run policy | Interactive UX, latency |

## The question bank

Twelve decisions, in asking order. Most intakes use 5–9 of them; branching and skipping do the
rest. For each: the question as you would say it, why it matters, the options with trade-offs,
when the ★ default moves, where the answer branches, when to skip, and what to record.

### 1. Outcome — what job, and what does done look like?

**Ask:** "What should this agent do, and how will we know it worked?"
**Why it matters:** every later choice — model strength, budget, quality bar — hangs off this.

| Option | Trade-off |
|---|---|
| Answer questions from our documents | Cheap to start; quality lives or dies on the documents and retrieval |
| Draft things a human reviews (replies, reports, code) | Safe first step; a human stays in charge; needs a review surface |
| Do a task end to end (triage, summarise-and-file, update records) | Most value, most risk; needs tools, approvals, and evals before it goes live |
| Something else | Describe it in a line, or paste an example of a good result |

**★ Default:** draft-with-review, when the job allows it — it proves value before anything can go
wrong in public. **Branch:** "end to end" adds decision 7 (tools and side-effects) in full;
"answer questions" adds a follow-up on where the documents live and how fresh they must be.
**Skip when:** the request already names the job and a checkable result — read it back instead.
**Record:** outcome contract (§3) — job, inputs, output, "done when".

### 2. Users — who is this for?

**Ask:** "Who will use this, and how bad is a mistake?"
**Why it matters:** it sets the quality bar, the approval design, and how much safety work is real.

| Option | Trade-off |
|---|---|
| Just me | Mistakes are cheap; simplest host, no multi-user auth; fastest to build |
| My team (named users) | Mistakes waste colleagues' time; needs logins and per-user limits |
| Customers / the public | Mistakes cost trust or money; needs approvals, evals, abuse and spend caps |
| Something else | Tell me roughly how many people, and who they are |

**★ Default:** match what the context says; if truly unknown, "my team" is the safe middle.
**Branch:** public users pull scale (6), approval (7), and eval bar (9) up the list and make
denial-of-wallet controls mandatory. "Just me" skips multi-tenancy and auth-depth questions.
**Skip when:** the user said "for me" / "for our customers" already. **Record:** users, risk class.

### 3. Data sensitivity — what data will it touch?

**Ask:** "What data will this agent see?"
**Why it matters:** sensitive data can rule out providers and hosts before price is even discussed.

| Option | Trade-off |
|---|---|
| Public or made-up data only | Any provider/host works; cheapest path; no special terms needed |
| Internal business data | Hosted APIs usually fine; check training-use and retention terms; keep logs clean |
| Personal / customer data | Data terms become pass/fail gates (no training use, retention/ZDR, region); consent and deletion paths needed |
| Regulated (health, finance, legal, minors) | Local or private-cloud first; residency and audit questions next; flag for qualified review — this is not legal advice |
| Something else | Describe the data in a line; never paste real secrets or records into chat |

**★ Default:** internal business data, with content capture off and redaction before anything
leaves the app. **Branch:** personal or regulated → ask residency + retention next, put
local/private options first in decisions 10–11, and treat provider data terms as gates (§5).
Public-only → skip retention/residency follow-ups entirely. **Skip when:** the data source is
already visible in the repo or request. **Record:** data class, residency, retention, deletion path.

### 4. Budget — what may this cost to run?

**Ask:** "What is the monthly budget for running this?"
**Why it matters:** it decides free tier vs paid API, how strong a model is affordable, and whether
the host may sleep.

| Option | Trade-off |
|---|---|
| Free only — $0 | Rate limits, sleepy hosts, no support; fine for a demo or personal tool; design for scale-to-zero |
| Small paid, up to ~$20/month | Real quotas, no sleep, still cheap; the usual sweet spot for a first launch |
| Production, $100+/month | Headroom for volume and a stronger model; needs caps, alerts, and a named owner |
| Something else | Give me a ceiling per month or per run, or say "you decide" |

**★ Default:** small paid, with a hard cap and alerts at 50/80/100% (§7). **Branch:** free only →
every later option list is free-tier only, paid providers and always-on hosts drop out, and you
warn once, plainly, about sleep, quotas, and no support. Production → ask who owns the bill and
what happens at 100% (stop, degrade, or alert-only). **Skip when:** an existing account/plan or a
stated ceiling already answers it. **Record:** monthly ceiling, per-run cap, who pays.

### 5. Latency — how fast must it feel?

**Ask:** "How fast does a reply need to be?"
**Why it matters:** real-time answers force streaming and a fast model tier; batch work can be
cheaper and stronger.

| Option | Trade-off |
|---|---|
| Chat-fast — first words in ~1–2 seconds, full answer streaming | Needs streaming end to end and a fast tier; may trade away some quality |
| A few seconds is fine (under ~10s) | Most model/host combos work; simplest build |
| Background — minutes are fine, notify me when done | Queue + worker; batch pricing may apply; needs a "done" notification path |
| Scheduled / overnight | Cheapest per run; skip latency design; ask schedule questions instead (12) |

**★ Default:** a few seconds, with streaming if the channel supports it. **Branch:** chat-fast →
streaming and time-to-first-token become requirements in provider/host selection; voice or live
audio, if mentioned, is a conditional branch that changes the shortlist, cost model, and evals.
Background/scheduled → skip this decision's follow-ups and go to schedule (12).
**Skip when:** the channel already implies it (a chat bot, a nightly job). **Record:** p50/p95 targets.

### 6. Scale — how much use, at peak?

**Ask:** "Roughly how many runs a day, and what is the busiest moment?"
**Why it matters:** volume times cost-per-run is the bill, and peak load is where quotas break.

| Option | Trade-off |
|---|---|
| Light — under ~50 runs/day | Almost any host/provider works; free or small tiers survive |
| Steady — hundreds to a few thousand a day | Needs real quotas, queueing, per-user caps, and a cost model with headroom |
| Spiky or public — unknown peaks | Backpressure, rate limits, abuse controls, and spend caps are mandatory, not optional |
| Something else | Give me a rough number; a guess we log beats no number |

**★ Default:** light, with caps set anyway. **Branch:** steady/spiky → ask about per-user fairness
and what happens when the cap hits (queue, degrade, refuse); check provider RPM/TPM at peak (§14).
Light + just-me → skip load questions. **Skip when:** users (2) already bounded it ("just me",
"our 5-person team"). **Record:** runs/day, peak/minute, headroom assumption.

### 7. Tools and side-effects — what may it change in the world?

**Ask:** "What is the agent allowed to do, not just say?"
**Why it matters:** this is the risk decision. Reads are cheap to forgive; sends, payments, and
deletes are not.

| Option | Trade-off |
|---|---|
| Read-only — look things up, answer, change nothing | Safest; no approval design needed; value capped at advice |
| Draft — prepare it, a human sends/saves/applies it | Most of the value, human stays in charge; needs a review surface |
| Write with approval — it proposes the exact action, a human approves that exact payload | Real automation with a brake; needs the approval contract (§10) and a dry-run period |
| Write on its own — fully automatic | Only after evals, caps, kill switch, and the launch gate (§13) all pass; highest ops burden |

**★ Default:** draft. Writes start disabled, mocked, or dry-run/outbox-only, always.
**Branch:** any write option → ask next, in order: who approves, must they see the exact payload
verbatim (yes — §10), how long is the dry-run period, and what must never happen. Irreversible or
financial actions add confirm-the-target. Read-only/draft → skip approval design, spend the
questions on quality bar instead. **Skip when:** the job (1) already fixed it ("draft replies").
**Record:** risk class, tool list with side-effect class each, approval owner, "must never" list.

### 8. Memory — what should it remember?

**Ask:** "Should the agent remember anything between conversations?"
**Why it matters:** memory is a privacy and correctness commitment, not a free feature. Stale or
wrong memory quietly poisons every later answer.

| Option | Trade-off |
|---|---|
| Nothing — each run starts fresh | Simplest and safest; users repeat context |
| This conversation only | Normal chat feel; session state with an expiry; no long-term store |
| Facts and preferences across sessions | Feels personal; needs consent, provenance, view/delete for the user, and expiry/review (§11) |
| Our documents (knowledge base) | Answers cite sources; needs freshness tracking and stale-doc removal |

**★ Default:** this conversation only; no durable memory. **Branch:** cross-session memory → ask
what may be stored, who can see/delete it, and how long it lives; untrusted content never writes
durable memory directly. Documents → ask where they live and how often they change.
**Skip when:** the job is one-shot (classify, extract, transform). **Record:** memory tier, consent,
retention, deletion path.

### 9. Eval bar — how good is good enough?

**Ask:** "How will we judge whether this is good enough to ship?"
**Why it matters:** without a number, "works well" ships on vibes and breaks in production.

| Option | Trade-off |
|---|---|
| I will eyeball a few examples | Fast, fine for a personal tool; no regression protection |
| A small test set — ~10 real cases + a few edge/abuse cases, pass rate agreed | The v0 minimum (§13); catches breakage on every change; small effort to build |
| A serious suite — 30–100 cases, graded automatically, gate on every release | Right for customer-facing or write-capable agents; real upkeep, real confidence |
| Something else | Name the cases you care about most; we start there |

**★ Default:** the small test set, with the pass bar proposed from the risk class (e.g. ≥85% usable
drafts) and recorded as an assumption if the user will not set one. **Branch:** customer-facing or
write-capable (2, 7) → the serious suite stops being optional; say so plainly. No historical data →
the first verified result becomes case #1. **Skip when:** an eval set already exists in the repo.
**Record:** suite size, pass bar, grader type, who labels.

### 10. Hosting — where does it run?

**Ask:** only if two good options genuinely split, or the user has an account/constraint:
"Where should this run?" Otherwise recommend and move on.
**Why it matters:** hosting decides sleep behaviour, time limits, and ops burden — not model quality.

| Option | Trade-off |
|---|---|
| Scale-to-zero / serverless | Cheapest at low volume, no server to babysit; cold starts and function time limits |
| Small managed PaaS | Always-on option, simple deploys; small monthly cost; some platform lock-in |
| Own VPS / self-hosted PaaS | Most control, flat cost, good for always-on bots; you own updates, backups, security |
| Local / private cloud | Data never leaves; you own the hardware and uptime; needed when data (3) demands it |

**★ Default:** scale-to-zero or small PaaS, managed Postgres if state is needed. Free-only budget
(4) removes always-on options; sensitive data (3) moves local/private to the front; long jobs or
WebSockets remove plain serverless. Verify current limits and prices on the official page, dated —
never from memory (`references/hosting-options.md`). **Branch:** scheduled work → the host must
actually fire on time; check that first. **Skip when:** an existing deploy setup answers it.
**Record:** host, why, checked date, exit path.

### 11. Provider and model — whose model, which tier?

**Ask:** only where the split is real (an existing account, a data-terms gate, local vs hosted):
"Any provider you already use, or must avoid?" Otherwise recommend from the scorecard (§5).
**Why it matters:** this is where cost, quality, data terms, and lock-in actually live.

| Option | Trade-off |
|---|---|
| Hosted API, cheap/fast tier first | Lowest cost and latency; strong tier only where evals demand it; data leaves to the provider under its terms |
| Hosted API, strong tier | Best quality for hard reasoning/code; cost per run climbs; still needs caps |
| Local open model | Data stays home, no per-token bill; hardware limits quality and speed; tool/structured-output support varies |
| Something else | Name the provider/account you have; we design behind the neutral adapter either way (§8) |

**★ Default:** hosted API with model tiering, behind the neutral contract, with a named fallback.
Sensitive data (3) makes training-use/retention/residency pass/fail gates before scoring; free-only
budget (4) restricts to free tiers or local. Verify model names, limits, and prices on official
docs at decision time, with source and date. **Branch:** local → ask about available hardware
honestly; do not promise hosted quality from a small local model. **Skip when:** migration mode
already fixed the starting point. **Record:** provider, pinned model snapshot, fallback, scorecard,
portability label (tested or untested — §8).

### 12. Schedule — does it run on its own?

**Ask:** "Should this run by itself on a schedule, or only when someone asks?"
**Why it matters:** unattended runs need a different contract — missed runs, overlaps, and a kill
switch — and they spend money while nobody watches.

| Option | Trade-off |
|---|---|
| Only when asked | Simplest; no scheduler, no surprise spend |
| On a schedule (hourly / daily / weekly) | Needs timezone, overlap and missed-run policy, heartbeat alert, run ledger (§13) |
| Triggered by events (webhook, new file, new ticket) | Responsive; needs signature checks, dedupe/idempotency, and a queue for bursts |
| Something else | Describe the trigger; we will shape it into one of the above |

**★ Default:** only when asked. **Branch:** scheduled/event → ask timezone, what happens on a
missed or duplicate run, and who gets alerted when it fails; dry-run before enabling; writes stay
behind the launch gate. **Skip when:** the request is plainly interactive chat.
**Record:** trigger, timezone, overlap/missed-run policy, kill switch owner.

## Confirm-back card and the edit-one-field loop

Intake ends with one card. Nothing is built before a clear yes.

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
```

Rules:

- Every line traces to an answer, a ★ default, or the assumptions log. No new decisions sneak in
  at card stage.
- **Edit one field, not the whole intake.** If the user changes one line, update that line, re-show
  the card with the change marked, and ask again. Settled decisions stay settled.
- The one exception: a change that invalidates a neighbour (budget → $0 kills a paid provider;
  data → regulated kills a hosted API). Then ask only that one follow-up decision, in the usual
  shape, and re-show the card.
- "Go" (or an equally clear yes) is recorded in the build sheet as `intake.confirm_back: approved`,
  with the decisions list beside it. Silence is not approval for anything with side-effects.

## Assumptions log and pause/resume state

Every default taken, "you decide", and skipped question is written down, not remembered:

- In `build-sheet.json`: `assumptions` (one string per assumption) and `intake.decisions`.
- In `LAUNCH.md`, in plain words, one line each:
  `decision / value chosen / why / how to change it`.
  Example: `Memory: none — not asked, the job is per-ticket. Change: say "remember customers".`
- The confirm-back card lists them under "Assumed:" so nothing is silently decided.

On "stop / pause", save the same state plus the questions still open, and say in one line how to
resume ("Say 'continue intake' and we pick up at decision 5 — nothing re-asked"). On resume, read
the saved state first; settled decisions are read back, never re-asked.

## Worked example — a full intake in six decisions

User: "I want an agent that helps our support team answer emails faster."

> **Decision 1 of ~6 — Who is this for, and what does done look like?**
> Why it matters: it sets the quality bar and how careful we must be with mistakes.
> 1. Just me — mistakes are cheap.
> 2. My team — a few named users; mistakes waste their time. ★ sounds like this one
> 3. Customers directly — mistakes cost trust; we will need approvals and evals.
> 4. Something else — a line is enough, or say "you decide".

User: "2, three of us. Drafts we can mostly send as-is."

> **Decision 2 of ~6 — What data will it see?**
> Why it matters: customer data can rule out some providers before price matters.
> 1. Public data only — any provider works, cheapest path.
> 2. Internal docs — hosted API fine; we check retention terms.
> 3. Customer emails — no training use, short retention, deletion path. ★ this one, from what you said
> 4. Regulated data — local/private first; tell me which rules apply.

User: "3. Customer emails, nothing regulated."

> **Decision 3 of ~6 — Budget?**
> Why it matters: it decides free tier vs paid API and how strong a model we can afford.
> 1. Free only — $0; rate limits and sleepy hosts.
> 2. Up to ~$20/month ★ — real quotas, no sleep, hard cap so it cannot surprise you.
> 3. $100+/month — headroom for volume and a stronger model.
> 4. Something else — a number, or "you decide".

User: "You decide." → ★ taken, logged as an assumption.

> **Decision 4 of ~6 — What may it do, not just say?**
> Why it matters: this is the risk decision. Drafts are forgiving; auto-send is not.
> 1. Draft only — a human always sends. ★ safest useful start
> 2. Send with approval — you approve the exact email first.
> 3. Send on its own — only after evals and a dry-run period pass.
> 4. Something else.

User: "1, draft only. Never auto-send."

Decisions 5–6 (speed, quality bar) are quick: "under 10 seconds" and "85% usable on 30 past
tickets". Memory, scale, hosting, and provider are defaulted and logged — the context already
answered them. Then the confirm-back card above, one "go", and building starts.

The bad version of the same intake, for contrast — one wall, half of it defaultable, all of it
homework:

> To build this I need: your budget, expected volume, latency target, data classification,
> retention policy, preferred provider, hosting platform, framework, memory requirements, tool
> list, approval flow, eval criteria, and deadline. Please answer all of the above.

## Anti-patterns — intake failures to catch in yourself

- **The wall.** More than one decision in a message. Split it; the user answers the first and
  ignores the rest anyway.
- **The quiz.** Asking what the repo, config, or first message already answered. Read first.
- **The menu with no recommendation.** Options with no ★ default push your job onto the user.
- **Jargon options.** "Serverless vs containerised vs bare metal" with no plain trade-off line.
  Say what it costs, what breaks, and what it locks in.
- **Platform first.** Provider/host questions before outcome and constraints. The answers cannot
  be good yet, and they anchor everything after them.
- **Silent defaults.** A default the user never sees is a decision made for them. Log it, list it
  on the card.
- **Restarting on edit.** One changed line on the card means one updated line, not a new intake.
- **Intake that never ends.** If you are past ~9 decisions, you are asking defaultable questions.
  Default, log, show the card.
