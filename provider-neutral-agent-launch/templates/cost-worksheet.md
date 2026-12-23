# Cost worksheet — <project> · updated <YYYY-MM-DD> · owner <name>

Fill from a real prototype run (token counts) and prices verified on the
provider's official pricing page. Never fill prices from memory.

## Inputs

| Input | Value | Source + checked date |
|---|---|---|
| Model(s), exact snapshot | <> | <> |
| Price in / out / cached, per 1M tokens | $<> / $<> / $<> | <pricing URL, YYYY-MM-DD> |
| Calls per run, by tier | <e.g. 2 cheap + 1 strong> | prototype run <date> |
| Input / output tokens per run, p50 | <> / <> | prototype, <n> runs |
| Input / output tokens per run, p95 | <> / <> | prototype, <n> runs |
| Tool/API fees per run | $<> | <> |
| Fixed infra per month (host+DB+queue+storage) | $<> | <host pricing URL, date> |
| Runs per day (now / peak) | <> / <> | assumption log row <> |
| Ceiling: per run / per month | $<> / $<> | outcome contract |

## Formula

```text
cost/run = Σ over model calls (input_tokens×p_in + output_tokens×p_out
                               + cached_tokens×p_cache) / 1,000,000
         + tool/API fees per run
         + fixed infra per month / (runs/day × 30)
monthly  = cost/run × runs/day × 30   (fixed infra already amortised into cost/run)
```

## Result

| Case | Cost/run | Cost/month | Headroom vs ceiling |
|---|---|---|---|
| p50 tokens, expected volume | $<> | $<> | <>% |
| p95 tokens, expected volume | $<> | $<> | <>% |
| p95 tokens, 3× volume | $<> | $<> | <>% |

If headroom is negative at 3× volume, change tier, routing, output cap, or
volume assumption now — not after launch. Levers, in order: smaller tier for
classify/extract/draft, cacheable stable prompt prefix, batch API for
non-urgent work, lower `MAX_TOKENS`, fewer tool round-trips, retrieval
instead of stuffing context.

## Hard controls (set before live traffic, then test by triggering them)

- [ ] Per-run cap: <max steps / tokens / $> · per-user cap: <> · per-day cap: <>
- [ ] Provider-side spend limit set at: $<>
- [ ] Alerts at 50% / 80% / 100% of monthly ceiling → sent to <person/channel>
- [ ] Automatic stop at 100%: kill switch = <exact flag/command, runbook link>
- [ ] Unauthenticated endpoint cannot spend money (auth + rate limit tested)
