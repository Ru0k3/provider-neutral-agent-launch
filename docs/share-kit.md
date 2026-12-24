# Share kit — draft

Draft only. Nothing here has been posted. Numbers below were verified
against the repository on 23 Dec 2026; re-verify before posting if time
has passed. Prices, model names, and platform limits change often, so
none are quoted here.

Repo: https://github.com/Ru0k3/provider-neutral-agent-launch

## One-line promise

Launch an AI agent you can move — pick the model, the host, and the tools
as separate decisions, so changing one does not mean rewriting the rest.

## Before / after

**Before:** You pick one provider's SDK on day one. The prompts, tools, and
hosting all grow around it. Six months later the price changes, or a better
model shows up, and moving means a rewrite. Nobody wrote down what "good"
looks like, so nobody can say if the new setup is actually better.

**After:** You start from the job. What should the agent do, and how will
you know it worked? Then you pick a provider with a scorecard, keep the
hosting choice separate, and put a small neutral contract between your code
and the vendor. Sending, posting, paying, and deleting stay off until a
human approves the exact action. If you switch providers later, the same
evals tell you whether the switch helped or hurt.

## Who this is for / not for

**For:**

- Founders and indie hackers shipping a first agent and not sure which
  model or host to pick.
- Developers whose agent works in a demo and now needs cost caps, evals,
  approvals, and a real deployment.
- Teams locked into one provider who want to move without a rewrite.
- Anyone making an agent run on a schedule, in the background, safely.

**Not for:**

- One-off prompts or a single chat answer. Just ask the model.
- Pure model trivia or benchmark watching with no agent to build.
- Software with no LLM in it.
- Buying hardware, or legal advice. The security and privacy checklists
  flag where you need a qualified review; they do not replace one.

## What is actually in the repo

- A skill (`SKILL.md`) your agent harness can load. It runs an interactive
  intake — one decision at a time, with a recommended default — instead of
  a wall of questions.
- Platform references: provider adapters, structured output and tools,
  hosting options, and the intake question bank. Coverage spans
  50+ named providers, hosts, and data services, checked against
  official docs on 23 Dec 2026 (discontinued ones are labelled as such).
- Evals: skill-level cases and a rubric, so "it feels better" becomes a
  pass rate you can check.
- An example app: a small FastAPI reference service that runs with a mock
  provider and no keys, so you can try the contract before spending
  anything. It is a reference, not a turnkey production system.
- Tests and CI: 1,436 passing tests, 97% branch coverage on the example
  service and 95% including helper scripts.
- Proof it gets used: the first agent created with this skill is
  [daily-industry-briefing-agent](https://github.com/Ru0k3/daily-industry-briefing-agent)
  (built Sep 2026; scheduled industry briefing with PDF Gmail delivery —
  secrets pending, and its workflow skips cleanly until they are set).

## Descriptions

**One line:**

Provider-neutral agent launch: design, build, evaluate, and deploy an AI
agent without locking into one model vendor or host.

**Short (2–3 sentences):**

Most agents get stuck to the first provider they tried. This skill keeps
the model, runtime, hosting, data, secrets, and schedule as separate
decisions, with an interactive intake, platform references, evals, and a
runnable example app. External writes stay off until a human approves the
exact payload.

**Long:**

Provider-Neutral Agent Launch is a skill and reference service for taking
an AI agent from idea to a tested, operated deployment without locking into
one model vendor or hosting platform.

It starts from the job, not the vendor: the outcome and how it is graded,
a small v0 with non-goals and a budget, a provider scorecard, the smallest
runtime that fits, a cost model with caps and alerts, and a hosting
decision made separately from the model decision. An interactive intake
asks one decision at a time and recommends a default, so you are never
staring at twenty questions. Platform references cover provider adapters,
structured output and tools, and hosting options across 50+ named
providers, hosts, and data services.

Safety is built in from the start. Sending, posting, paying, and deleting
begin disabled, mocked, or dry-run, and go live only behind an approval
gate bound to the exact payload. Evals give you a pass rate instead of a
feeling, and the example app — a small FastAPI service that runs on a mock
provider with no keys — proves the neutral contract in code before you
spend anything. The suite is 1,436 passing tests at 97% branch coverage on the example service (95% including scripts).

It is for founders, indie hackers, developers, and teams launching,
migrating, hardening, or scheduling an agent. It is not for one-off
prompts, model trivia, or software with no LLM.

## Instagram caption draft

Your agent should not be married to the first API key you ever pasted. 💍🚫

I kept seeing the same trap: pick a provider on day one, build everything
around its SDK, then moving later means a rewrite.

So I built Provider-Neutral Agent Launch — a skill that treats the model,
the host, the data, and the schedule as separate decisions.

What is inside:
→ An intake that asks one decision at a time, with a sensible default
→ References for providers, tools, structured output, and hosting
→ Evals, so "better" is a number, not a vibe
→ An example app you can run with a mock provider. No keys, no spend.
→ Approvals before the agent can send, post, pay, or delete anything

Link in bio. Star it if it saves you a rewrite later. ⭐

#AIagents #BuildInPublic #IndieHacker #LLM #OpenSource #DevTools
#SoftwareEngineering #AIEngineering

## LinkedIn post draft

A model provider is not your app host. Treating them as one decision is
how agents get locked in.

I have seen the pattern more than once: a team picks a provider's SDK on
day one, the prompts and tools grow around it, and six months later a price
change or a better model means a rewrite instead of a config change.
Worse, nobody wrote down what "good" looked like, so the team cannot even
tell whether the new setup is better.

Provider-Neutral Agent Launch is my attempt to fix the starting point. It
is an open-source skill, plus a runnable reference service, for designing,
building, evaluating, and deploying an AI agent without assuming one
vendor or one host.

A few ideas it is built on:

1. Start from the job. Define the outcome and how it is graded before
   choosing a provider or a host.
2. Keep the decisions separate. Model, runtime, hosting, data, secrets,
   and schedule each get their own call.
3. Ask one decision at a time. The interactive intake recommends a
   default instead of handing you a form.
4. Writes stay off until approved. Sending, posting, paying, and deleting
   start mocked or dry-run, and an approval covers the exact payload —
   change the payload, the approval is void.
5. Evals over vibes. A small honest eval set, run on every change, beats
   a large stale one never run.

The repo includes platform references, eval cases with a rubric, and an
example FastAPI app that runs on a mock provider with no keys, so you can
try the contract before spending anything. To be clear about limits: the
example is a reference implementation, not a turnkey production system,
and model names, prices, and platform limits are deliberately not quoted
as current fact — verify them with the provider before you commit.

If you are launching a first agent, migrating off a provider, or hardening
a demo before real users arrive, I would value your feedback — especially
where the guidance breaks for your stack.

Repo: https://github.com/Ru0k3/provider-neutral-agent-launch

#AIagents #LLM #OpenSource #SoftwareEngineering #BuildInPublic

## Reel script outline

Total target: 30–45 seconds. One idea per beat. Show the repo on screen,
not a talking head over a blank wall.

- **Hook (first 2 seconds):** On screen, big text: "Your agent is locked
  in. You just don't know it yet." Say it plainly, no intro, no "hey guys."
- **Beat 1 — the trap (seconds 2–12):** "You picked one provider's SDK on
  day one. Now the prompts, tools, and hosting all depend on it. Moving
  means a rewrite." Show a simple diagram: one box labelled with a generic
  provider, everything wired into it.
- **Beat 2 — the fix (seconds 12–28):** "This skill splits the decisions:
  model, host, data, schedule. It asks you one question at a time, with a
  recommended default. And the agent cannot send, post, or pay until you
  approve the exact action." Show the intake question and the approval
  prompt on screen.
- **Beat 3 — proof you can touch (seconds 28–38):** "There is an example
  app that runs with a mock provider. No keys. No spend. Plus evals, so
  'better' is a pass rate, not a feeling." Show the app answering a request
  locally.
- **CTA (last 3 seconds):** "Link in bio. Star it before your next rewrite,
  not after." End on the repo name, held for a beat so it can be read.

## Carousel slide outline (9 slides, one idea each)

1. **Hook:** "Your agent is locked in. You just don't know it yet."
2. **The trap:** One SDK on day one → prompts, tools, and hosting grow
   around it → moving means a rewrite.
3. **The root cause:** A model provider is not your app host. One decision
   was doing the work of six.
4. **The split:** Model, runtime, hosting, data, secrets, schedule —
   decided separately, changed separately.
5. **Start from the job:** What should the agent do, and how will you know
   it worked? Answer that before picking a vendor.
6. **One decision at a time:** The intake asks a single question, offers
   options with trade-offs, and marks a recommended default.
7. **Writes stay off:** Send, post, pay, delete — mocked or dry-run until
   a human approves the exact payload.
8. **Try it free:** Example app, mock provider, no keys. Evals turn
   "feels better" into a pass rate.
9. **CTA:** "Provider-Neutral Agent Launch — link in bio. Star it before
   your next rewrite, not after."

## Suggested GitHub repo description (suggestion only)

Design, build, evaluate, and deploy an AI agent without locking into one
model vendor or host — interactive intake, platform references, evals,
and a runnable example app.

## Suggested GitHub topics (suggestion only)

```text
ai-agents
llm
provider-neutral
vendor-lock-in
llm-ops
ai-engineering
evals
structured-output
tool-calling
mcp
fastapi
python
deployment
open-source
```

## Keywords

provider-neutral agent, vendor lock-in, AI agent launch, LLM app
deployment, model provider migration, agent evals, structured output,
tool calling, MCP, approval gate, human in the loop, cost caps, agent
hosting, scheduled agent, background agent, agent hardening, FastAPI
example, mock provider, portability, build sheet
