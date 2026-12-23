# Decision <NNNN>: <short title, e.g. Model provider and app host for v0>

- Status: proposed | accepted | superseded by <NNNN>
- Date: <YYYY-MM-DD> · Deciders: <names> · Owner after launch: <name>
- Revisit when: <trigger, e.g. price change, deprecation notice, volume > X/day>

## Context

<2–4 lines: the job, the outcome contract numbers that matter (quality bar,
latency, volume, cost ceiling, risk class), and the constraint forcing a
choice now. Link the assumptions log rows this rests on.>

## Options

| Option | Quality on our evals | Cost at target volume | Exit cost | Why not / risk |
|---|---|---|---|---|
| <chosen> | <pass rate, suite version> | <$/month, worksheet link> | <what a swap touches> | — |
| <alternative> | | | | |
| Do nothing / defer | | | | |

Pass/fail gates checked first (capabilities, data terms, region, quota,
licence, account access): <pass/fail per option; a fail removes the option>.

Facts verified on official docs, not memory:
<claim> — <source URL> — checked <YYYY-MM-DD>. (One line per model name,
price, limit, or spec version used above.)

## Decision

<One paragraph: what we picked, exact model snapshot/version pinned, fallback
and its trigger, host, and what stays provider-neutral (adapter boundary).>

## Consequences

- Good: <what this buys>
- Bad / accepted risk: <lock-in, ops burden, missing feature> — mitigation: <>
- Portability: tested (mock + <second provider/local>) | untested — do not
  claim provider-neutral while untested.
- Rollback / exit step: <exact action, e.g. flip PROVIDER flag to fallback;
  old path kept until evals pass on the new one>
