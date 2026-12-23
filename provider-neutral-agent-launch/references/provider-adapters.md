# Provider Adapter Reference

Last verified: 23 Dec 2026

Use this reference when selecting, comparing, or implementing a model
provider behind a provider-neutral agent. It is a decision and mapping
reference, not a price list and not a model catalogue.

Rules that govern everything below:

- **No model name, price, quota, context size, or region in this file is a
  launch fact.** Model IDs, prices, limits, and availability change and
  deprecate. At implementation time, read the provider's official model,
  pricing, limits, and deprecation pages, pin the exact model ID (a dated
  snapshot where the provider offers one), and record what you read, with
  the date, in `build-sheet.json` (schema near the end of this file).
- **Official sources only.** Every provider claim below traces to that
  provider's own documentation (see Sources). Anything that could not be
  verified against an official source on 23 Dec 2026 is either deleted or
  explicitly marked "verify at launch".
- **OpenAI-compatible does not mean behaviour-compatible.** A compatible
  endpoint usually covers a subset: tool choice, strict schemas, usage
  fields, reasoning fields, state, and error shapes diverge silently.
  Probe and contract-test the exact endpoint + model pair (see
  Capability probing).
- **The adapter owns translation; the application owns truth.** Tools,
  approvals, state, memory, budgets, and validation live in the
  application. Provider state (conversations, sessions, stored responses)
  is an optimisation with retention consequences, never the only copy of
  anything you must keep, delete, or audit.
- Re-verify on every provider/model/SDK upgrade and rerun the same
  contract tests and evals on at least two providers (or one provider
  plus a local/mock adapter) before claiming portability.

Companion reference: `structured-output-and-tools.md` covers schema
dialects, strict modes, and tool-call wire shapes in depth. This file
covers which surface to use, what differs, and what to record.

Read when: choosing a provider, mapping a new endpoint onto the neutral
contract, or checking whether a capability claim survives a provider
switch. Contents: neutral contract, capability matrix, first-party
providers (OpenAI, Claude, Gemini), Ollama, vLLM, Mistral, the wider
verified provider set, cloud platforms (Bedrock/Azure/Vertex), MCP/A2A,
cross-cutting contracts, build sheet, migration checklist, sources.
Read only the section for the provider in front of you; this file is long
on purpose and is not meant to be loaded whole.

## 1. The neutral contract

Keep one application boundary. Every adapter — hosted API, agent SDK,
managed runtime, local server — implements it or is wrapped until it does.

```text
run_agent(request: AgentRequest) -> AgentResult
stream_agent(request: AgentRequest) -> Iterator[StreamEvent]
register_tool(tool: ToolDefinition, handler) -> None
resume_session(session_id, input) -> AgentResult
request_approval(action, details) -> ApprovalResult   # application-side
cancel_run(run_id) -> CancelResult                    # where supported
```

### AgentRequest

| Field | Notes |
| --- | --- |
| `input` | Typed items, not a bare string: text, image, audio, file references, tool results. Adapters map to provider content blocks/parts. |
| `instructions` | System/developer guidance, versioned in the repo. Note: some providers treat per-request instructions differently from a first developer/system message for caching and state chaining — check before assuming equivalence. |
| `tools` | Names from the tool registry (below), not raw provider tool JSON. |
| `output_schema` | Optional JSON Schema for the final answer; adapter maps to the provider's strict mechanism or reports unsupported. |
| `session_id` / `state_ref` | Opaque application ID; the adapter resolves it to provider state (conversation ID, previous response ID, interaction ID, session object) or to application-held history. |
| `reasoning` | Neutral effort level (`minimal`/`low`/`medium`/`high`/`max`-style); adapter maps per provider and records the mapping (see Reasoning/effort mapping). |
| `budgets` | Max turns, max tool calls, max output tokens, wall-clock deadline, cost ceiling. Enforced by the application even when the provider also has limits. |
| `metadata` | Tenant/user/run IDs for tracing and abuse controls. Never put secrets or unnecessary PII in provider metadata fields. |
| `idempotency_key` | For background/batch submission and any retryable side effect. |

### AgentResult

`run_agent` never returns a bare string. It returns:

| Field | Notes |
| --- | --- |
| `status` | One of `completed`, `refused`, `incomplete`, `blocked_safety`, `needs_input`, `needs_approval`, `failed`, `cancelled`. Refusal/incomplete/safety-block are normal outcomes, not exceptions. |
| `text` | Final text, if any. May be empty on refusal/block. |
| `structured` | Parsed + application-validated object when `output_schema` was set; `null` with a reason when parsing/validation failed. Strict mode constrains shape, not truth — always validate business rules. |
| `tool_events` | Ordered record: tool name, call ID, arguments (redacted as needed), result status, latency. Includes hosted/server tool calls the provider ran. |
| `usage` | Normalised: input tokens, output tokens, cached-input tokens, reasoning tokens where reported, plus the raw provider usage object preserved verbatim for audit. Providers report different fields at different times; never invent missing numbers. |
| `finish_reason` | Normalised reason plus the raw provider value (`stop_reason`, `finishReason`, response `status`, etc.). |
| `state_ref` | Resumable reference (provider IDs + application session ID), or `null` for stateless adapters. |
| `warnings` | Non-fatal translations: dropped fields, unsupported options ignored, truncated history, cache miss expectations. Silent dropping is a bug; record it here. |
| `provider` | Provider, platform, API surface, model ID as returned by the provider (not just as requested — auto-routing/aliases can change it), SDK name + version. |
| `trace_id` | Correlation ID joining application logs, provider request IDs, and traces. |

### StreamEvent

Normalise every provider stream into one event union; do not leak raw
provider events past the adapter:

```text
run_started | text_delta | reasoning_delta (summary only, if exposed)
tool_call_started | tool_call_delta | tool_call_completed
tool_result | approval_requested | usage | warning
refusal_delta | completed (with AgentResult) | failed (with error)
```

Provider streams differ in kind, not just names: typed item/step events
(OpenAI Responses, Gemini Interactions), content-block SSE (Claude
Messages), candidate/part chunks (Gemini GenerateContent), chat-chunk
deltas (OpenAI-compatible), newline-delimited JSON (Ollama native).
Usage may arrive only at the end, incrementally, or not at all on some
compatible endpoints — treat streamed usage as best-effort and reconcile
with the final response. A stream that ends without a terminal event is
`incomplete`, not success. Preserve opaque continuation data the
provider requires you to replay (thinking blocks/signatures, encrypted
reasoning items, thought signatures) exactly as received; stripping it
breaks multi-turn tool use on several providers.

### Tool registry

One registry is the source of truth; adapters render it per provider.

Each tool definition records:

- `name` (namespaced, intent-level, few tools — prefer
  `orders.refund` over five low-level verbs), `description` with when to
  use / when not to use, and 1–3 usage examples.
- `input_schema`: portable JSON Schema subset (see
  `structured-output-and-tools.md`); strict-capable where the provider
  supports it. Keep schemas small; token-budget tool outputs and return
  summaries/IDs instead of bulk data.
- `handler`: application code. The model never executes anything except
  through a handler or an explicitly chosen hosted tool.
- `side_effect_class`: `read`, `write_reversible`, `write_irreversible`,
  `external_send`, `spend`. Drives approval policy.
- `approval`: `never`, `policy` (rules), or `always`; approvals bind the
  exact tool + arguments + target + expiry (see Guardrails).
- `timeout`, `idempotent` (bool + key strategy), `retry_policy`.
- `deferred`: whether the tool can be loaded on demand via tool search /
  deferred loading instead of occupying every prompt.
- `version`: tool definitions are versioned and pinned/hashed; a changed
  definition is a changed contract — re-run tool-selection evals.
  Treat tool descriptions from remote MCP servers as untrusted input
  (see MCP security).

The loop is bounded everywhere: max turns, max tool calls, deadline,
and a no-progress detector. Parallel tool calls: execute only
independent calls concurrently; serialise anything with side effects on
shared state, and return results keyed by call ID in the order/shape the
provider expects.

## 2. Capability matrix

Fill one column per candidate (provider + platform + API surface +
model). "Supported" means verified on that exact combination, with a
contract test, not read off a marketing page. Record the filled matrix
in `build-sheet.json`.

| Capability | What to record |
| --- | --- |
| Tools | Function tools; parallel calls; `tool_choice` modes (auto/required/named/none); strict tool schemas; tool search / deferred loading; custom/free-form tools; hosted/server tools (which ones, who executes, sandbox boundaries); MCP client support (hosted connector vs your own client); computer/browser use. |
| Strict structured output | Mechanism name; schema dialect limits (keywords, depth, optional/union caps); refusal/incomplete behaviour; whether it composes with tools in one request; grammar/schema caching and its retention. |
| Streaming | Event model; tool-call streaming granularity; usage in stream; resumability after disconnect; time-to-first-token behaviour. |
| MCP / A2A | MCP spec revision supported, transports, auth; A2A version if the agent is exposed/called as a peer. |
| Background / batch | Async single-run mode; batch API; completion windows; webhook vs polling; cancellation; state machine and retention while queued/running. |
| Caching | Prompt-cache model (automatic vs explicit breakpoints), TTLs, minimum prefix, what invalidates, cache pricing basis (verify fresh), semantic/response caching if any (application-owned by default). |
| Compaction / context | Context window (verify per model), truncation behaviour, provider compaction/summarisation, context-editing features, long-context pricing tiers if any. |
| State | Stateless replay vs provider-held state (IDs, TTL, deletion, export); session objects; what is stored where; fork/branch support. |
| Refusal shapes | How refusal, safety block, truncation, and schema-enforcement failure surface (HTTP status vs in-band status/stop reason); fallback-model features. |
| Errors / rate limits | Error taxonomy mapping (see §12), `Retry-After` behaviour, RPM/TPM/concurrency limits, quota tiers, priority/flex service tiers. |
| Retention / ZDR | Default retention per feature (state, background, batch, files, traces, caches, hosted tools), ZDR eligibility per feature, training-use policy, deletion APIs. |
| Region / residency | Regions available, data-residency commitments, cross-region routing, where hosted tools/sandboxes run. |
| Auth | API key, OAuth, cloud IAM/workload identity, mTLS, per-user delegation; key scoping, rotation, spend limits per key/project. |
| Multimodal / realtime | Input/output modalities, file handling, realtime voice/session APIs, transcription/TTS — as separate axes, not assumed from text support. |
| Embeddings / RAG | Embedding models + dimensions, hosted file search/vector stores, grounding/citations — separate axis with its own retention. |
| Reasoning controls | Effort/thinking parameters, budget tokens, summary exposure, replay requirements. |
| Observability | Provider tracing, request IDs, usage reporting granularity, OTel export, eval tooling. |
| Lifecycle | Model snapshot pinning, deprecation policy + notice period, beta features in use and their headers, SDK versioning. |

Scoring: weight by the product's actual needs, require hard gates first
(region, retention, auth, budget), and keep the losing columns — the
matrix is also the migration plan.

## 3. OpenAI (first-party)

Primary surface for new agent work: the **Responses API**. Chat
Completions is the legacy turn-based interface; keep it only for
existing integrations or compatible-endpoint portability, and expect new
agentic features (hosted tools, background mode, state chaining,
reasoning-state preservation) on Responses first. Verify current
positioning on the official docs at launch; do not hard-code model IDs
from memory.

- **State options** (choose one per product, record retention for each):
  1. Stateless replay: send full input items each turn; preserve every
     output item, including reasoning items (encrypted reasoning content
     enables stateless/ZDR continuation), unmodified and in order.
  2. `previous_response_id` chaining: provider holds the thread;
     per-request `instructions` do not carry over, while a developer
     message in the initial input does.
  3. Conversations API: durable conversation object with its own ID;
     items are added automatically. Cannot be combined with
     `previous_response_id`.
  Stored responses/conversations have retention consequences; `store:
  false` and ZDR change what is kept — but background mode temporarily
  stores response data even with `store: false`/ZDR (official background
  guide). Record that exception in the build sheet.
- **Hosted tools**: web search, file search (vector stores), code
  interpreter, image generation, hosted MCP/connectors, computer use —
  verify the current list, per-tool pricing, and data handling at
  launch. Hosted tools execute on OpenAI infrastructure: decide per
  tool whether data may go there, and surface hosted calls in
  `tool_events` with citations/sources where returned.
- **Function tools**: strict schemas, `parallel_tool_calls`,
  `tool_choice`, namespaces/additional-tools patterns and tool search —
  verify current names/shapes; map to the registry, keep handlers
  application-side, approval-gate side effects.
- **Structured outputs**: schema-bound text format on Responses;
  refusal is a distinct output type, and incomplete (e.g. max output
  tokens) can return partial/non-conforming output — branch on response
  status and item types before parsing.
- **Background mode + webhooks**: `background: true` for long runs;
  persist the response ID immediately; subscribe to
  `response.completed` / `failed` / `incomplete` / `cancelled` webhooks,
  verify signatures, dedupe on the webhook ID header, return 2xx fast
  and hand off to a worker; polling by ID is the fallback. Completion
  windows/service tiers and any discounts are pricing facts — verify
  fresh, never copy from this file.
- **Batch API**: separate from background mode; for bulk offline work.
  Record window, file-based input/output, and retention.
- **Caching**: prompt caching is prefix-based; structure prompts
  static-first. Verify minimum prefix, TTL/retention options, and
  cached-token pricing per model at launch.
- **Compaction**: context-management/compaction options exist on
  Responses — verify current parameter names and whether compaction is
  server-side, what it drops, and how it interacts with state chaining
  before relying on it; application-side summarisation remains the
  portable fallback.
- **Agents SDK** (Python/TypeScript): agent loop with handoffs
  (represented to the model as tools), agents-as-tools, input/output/
  tool guardrails (tripwire exceptions; tool guardrails do not cover
  handoffs or hosted tools), sessions (SQLite/Redis/SQLAlchemy/
  Conversations-backed and others — verify current backends),
  human-in-the-loop approvals, and tracing. Tracing is on by default
  and exports run data (including sensitive inputs/outputs unless
  configured otherwise) — decide explicitly, disable or redact where
  required, and note ZDR interaction. The SDK defaults to Responses;
  non-Responses/LiteLLM-style backends are best-effort — verify feature
  gaps (hosted tools, usage reporting) per backend. Pin the SDK version;
  it has moved fast.
- **Realtime**: separate session-based API for voice/multimodal; treat
  as its own adapter surface (see §11), not a flag on Responses.
- **Auth**: project API keys with per-project limits; verify current
  options for workload identity / key scoping at launch. Never send the
  key to a configurable base URL without an allowlist (see §13).

## 4. Anthropic Claude (first-party)

Primary surface: the **Messages API**. Content is typed blocks
(`text`, `thinking`/`redacted_thinking`, `tool_use`, `tool_result`,
`server_tool_use` and server-tool result blocks, `document`, `image`,
etc.) — the adapter must round-trip blocks it does not understand
instead of flattening history to text. Thinking blocks must be passed
back unmodified and in original order where the API requires it; a
modified block can 400. Verify the current replay rule per model/
feature at launch.

- **Structured outputs**: JSON outputs via `output_config.format`
  (`type: "json_schema"` + schema) constrain the response text;
  `strict: true` on a tool definition constrains tool inputs. They
  compose in one request. The older top-level `output_format` and its
  beta header are deprecated in favour of `output_config.format` —
  do not build new code on them. Check `stop_reason` before parsing:
  refusal and `max_tokens` truncation return HTTP 200 with output that
  may not match the schema. Schema keyword support is partial (some
  constraints rejected or unenforced) — validate ranges/lengths/enum
  casing in the application. Schema/grammar caching has a retention
  window (official docs describe up to 24 hours) — do not put secrets
  in schemas. Verify model/platform availability and ZDR eligibility
  per feature at launch.
- **Thinking / effort**: extended/adaptive thinking and
  `output_config.effort`-style controls trade tokens for thoroughness;
  exact parameter names, allowed values, and defaults are model-
  dependent — verify, map from the neutral effort level, and record
  the mapping. Changing thinking/effort settings can invalidate prompt
  caches; keep settings stable within a conversation where possible.
- **Prompt caching**: explicit `cache_control` breakpoints (5-minute
  default TTL, 1-hour option) over a `tools → system → messages`
  prefix hierarchy; a change invalidates that level and everything
  after it. Deferred tools (`defer_loading` + tool search) keep the
  cached prefix intact. Server-tool results get automatic breakpoints
  when caching is already enabled. Verify minimums/pricing fresh.
- **Server tools**: web search, web fetch, code execution, MCP
  connector, tool search, and others — verify the current list,
  versions (tool type strings are dated), pricing, and which run where.
  Computer/browser use runs against an environment you supply via SDK
  toolsets — sandbox it and approval-gate it.
- **Batch**: Message Batches API for async bulk work, including server
  tools and thinking; cache hits in batches are best-effort. Discounts
  are pricing facts — verify fresh.
- **Compaction / context editing**: provider features exist in this
  area (compaction blocks, context management) — verify current names,
  beta status, and platform availability before relying on them;
  application-side summarisation is the portable fallback.
- **Agent SDK** (Python/TypeScript, `claude-agent-sdk` /
  `@anthropic-ai/claude-agent-sdk`): Claude Code's agent loop, built-in
  tools, permissions, sessions, hooks, subagents, MCP, and skills as a
  library in a process you operate. You own hosting, state location,
  and scheduling. Note the terms governing use in products for your
  own customers, and that third-party products must not offer
  claude.ai login unless approved — verify current terms at launch.
- **Managed Agents**: Anthropic-hosted agent harness (agent /
  environment / session / events), sessions in an Anthropic-managed
  sandbox or a self-hosted sandbox; beta header required for raw HTTP
  (SDKs set it) at last verification — verify status, header, pricing
  (tokens plus session runtime), retention (transcripts persist until
  deleted), and ZDR/HIPAA eligibility, which have historically lagged
  the Messages API. Do not assume parity.
- **Files / skills**: Files API for upload-once references; Agent
  Skills packages (see §17) on the Messages API — verify platform
  availability (historically not on every cloud platform).

## 5. Google Gemini

Two surfaces in one SDK (`google-genai`): **GenerateContent** (the
original, now legacy-labelled but still supported) and the
**Interactions API** (generally available since June 2026 and the
recommended interface for new projects, per official docs checked
23 Dec 2026). New agentic capabilities land on Interactions first.
Choose deliberately and record why:

| Aspect | GenerateContent | Interactions |
| --- | --- | --- |
| SDK call | `client.models.generate_content()` | `client.interactions.create()` |
| State | Application-held history / chats helper | `previous_interaction_id` server-side state, or stateless mode |
| Streaming | `streamGenerateContent` chunks | `stream=True` with typed step/delta events |
| Function calling | `functionCall`/`functionResponse` parts | `function_call` steps |
| Structured output | Response format in generation config | Top-level response format (verify current shape) |
| Background | — (batch is separate) | `background=true` for long-running work (verify) |
| Known gaps | New agent features may not arrive | At last verification: no Batch API, no explicit caching (implicit via stored state), no custom safety settings, no automatic function calling (Python) — re-verify, this list moves |

- **Models: verify, do not copy.** Gemini model IDs deprecate and
  auto-route on a fast cadence; IDs that were current months ago may
  already redirect or shut down. At launch: read the official models
  and deprecations pages, pin the exact ID, check the shutdown/
  auto-routing date, and record the model ID actually returned.
  This file intentionally names no current Gemini model.
- **Function-call IDs and thought signatures**: current Gemini models
  return a unique `id` on every function call — echo the exact `id` in
  the function response. Thought signatures are opaque encrypted
  reasoning context: preserve the whole part/step (including the
  signature) and replay it unchanged, especially on the current
  tool-calling turn, where a missing/altered signature can 400.
  Official SDKs handle this if you keep their history objects; manual
  REST/history surgery is where it breaks. The same applies through
  OpenAI-compatible endpoints, where the signature rides in an
  extension field that generic clients may drop — contract-test it.
- **Safety blocks**: a blocked prompt can return no candidates with
  `promptFeedback.blockReason`; a blocked candidate surfaces via
  finish reason / safety ratings. Map both to `blocked_safety`, do not
  retry the identical prompt blindly, and do not assume adjustable
  safety settings override built-in protections. Interactions may not
  expose custom safety settings (see gaps above) — that alone can
  decide the surface for some products.
- **Built-in tools**: grounding/search, code execution, URL context,
  maps, file search, computer use and others have existed across
  surfaces with different availability — verify each tool on the exact
  surface + model at launch; only claim what the official page for
  that surface lists. Citations/grounding metadata shapes differ
  between surfaces; normalise into `tool_events`/citations.
- **Developer API vs Vertex AI (Google Cloud)**: same SDK family,
  different auth, endpoints, quotas, regions, and feature timing.
  Developer API: API key (`GEMINI_API_KEY`), sent as a header — never
  in the URL query string, where it leaks into logs. Vertex: Google
  Cloud project + location with IAM/workload identity (ADC/service
  accounts), VPC/residency controls, and enterprise terms. Verify
  current environment variable names, endpoint forms, and which
  surface (Interactions vs GenerateContent) is available on Vertex
  for your region/model before committing. Treat them as two platform
  columns in the matrix, not one "Gemini" column.
- **Retention**: stored interactions have a retention window (official
  docs describe tier-dependent retention; verify current numbers) and
  stateless mode exists — record which you use. Batch, explicit
  context caching, and file handling each carry their own retention.

## 6. Ollama (local and Cloud)

Two different products behind similar APIs. Do not conflate them.

- **Local server**: native API at `http://localhost:11434/api`
  (`POST /api/chat`, newline-delimited JSON streaming, `stream: false`
  for a single JSON response), plus OpenAI-compatible
  (`/v1/chat/completions`, Responses-style) and Anthropic-compatible
  (`/v1/messages`) subsets. No API key locally — which means no auth:
  never expose the port publicly; bind localhost/private network or
  put an authenticated TLS proxy in front.
- **Ollama Cloud**: hosted models via `https://ollama.com` with a
  bearer API key (`OLLAMA_API_KEY`), or `:cloud` models through a
  signed-in local server. **Cloud does not support structured outputs**
  (official structured-outputs page, checked 23 Dec 2026) — if the
  product needs schema-enforced output, Cloud is disqualified or needs
  application-side validate-and-repair with honest failure rates.
  Verify current cloud limits, model list, and privacy/retention at
  launch.
- **Compatibility subsets**: OpenAI/Anthropic-compatible endpoints
  cover a subset (e.g. tool-choice controls, deferred tools, hosted
  web search, stateful Responses features such as
  `previous_response_id`/`conversation` have been unsupported).
  Contract-test the exact subset you use.
- **Thinking / capability probe**: models differ in vision, thinking,
  and tool-calling support. Probe with `/api/show` (capabilities +
  metadata) at startup and in CI; fail closed or degrade explicitly
  when a required capability is absent. Thinking controls (`think`,
  reasoning effort mapping) are model-dependent — discover supported
  values from model metadata instead of assuming.
- **Pinning**: pin model tags **and digests**, Ollama server version,
  context length, and sampling defaults in the build sheet. An
  unpinned tag is a silent model swap. Record model licence
  obligations for anything you redistribute or host for others.
- Structured output locally: JSON schema via the native `format`
  field, or `response_format` on the OpenAI-compatible endpoint;
  still validate in the application. Tool calling quality is
  model-dependent — eval it, do not assume parity with hosted models.

## 7. vLLM (self-hosted serving)

vLLM is an inference server, not an agent runtime: your application
owns the loop, tools, state, and auth in front of it.

- Serve with explicit flags and record them all in the build sheet:
  model + revision, `--enable-auto-tool-choice` and
  `--tool-call-parser <name>` for tool calling, `--reasoning-parser
  <name>` for reasoning models, structured-output backend, max model
  length, GPU/memory utilisation, concurrency/sequence limits, API
  key (`--api-key`) or an authenticating proxy. Parser names are
  model-family-specific; a wrong parser silently yields text instead
  of tool calls — contract-test with the real model.
- **Reasoning field**: current vLLM returns reasoning in a `reasoning`
  field (renamed from `reasoning_content`; older versions/clients may
  still emit/read the old name). Read the field your pinned version
  actually emits, including in streaming deltas, and never show raw
  reasoning to end users by default. Tool calls are parsed from
  content, not from reasoning.
- Structured outputs (JSON schema / regex / grammar) depend on the
  backend and model/parser combination; the supported matrix is
  per-model — verify on the official docs for your version and test.
- Pin vLLM version, model revision, chat template, and tokenizer
  together; upgrades change parsers and templates. Capacity-plan
  KV-cache/context/concurrency; add request timeouts, queue limits,
  and metrics. The OpenAI-compatible surface is a subset — same
  probing rules as everywhere else.

## 8. Mistral

- **Chat Completions** is the native stateless surface (application
  holds history); an OpenAI-compatible endpoint has been in public
  preview — verify status before depending on it.
- **Agents / Conversations**: reusable agents with instructions and
  model settings, stateful conversations, handoffs, and built-in
  connectors/tools (code execution, web search, image generation,
  document libraries). SDK access has been under `client.beta.*` —
  treat as beta: pin SDK, expect change, isolate behind the adapter.
- **Responses API**: stateless OpenAI-Responses-format endpoint
  (`/v1/responses`) in public preview at last verification, with
  structured outputs (`text.format`), streaming, function calling
  (including namespaces), model-dependent reasoning effort, and ZDR
  coverage claimed for the endpoint — verify preview status, ZDR
  scope, and feature list at launch before building on it.
- **Managed agents / Agents SDK / workflows**: Mistral also ships an
  agents SDK and managed deployment options; verify current names,
  status (preview vs GA), and where code/tools execute.
- Guardrails features exist for agents/conversations/chat — verify
  shape and whether they are blocking or advisory (see §10).
- Record EU residency/retention terms from official docs if that is
  the reason for choosing Mistral; do not assume from headquarters
  location.

## 9. Wider verified provider set (checked 23 Dec 2026, official docs)

Everything in this section was verified against the provider's own docs
on 23 Dec 2026. No model IDs, prices, quotas, or context sizes are
quoted; those change and must be read at launch. "OpenAI-compatible"
below always means the Chat Completions shape at the stated base URL,
which the example app reaches with `PROVIDER=openai_compatible` plus
`BASE_URL` and `OPENAI_COMPATIBLE_API_KEY`. Compatibility is a wire
shape, not a behaviour promise: strict schemas, tool choice, usage
fields, and error shapes still diverge per endpoint + model, so
contract-test the exact pair.

### Hosted APIs with their own shape

- **Cohere** — native Chat API v2, plus an OpenAI Compatibility API at
  `https://api.cohere.ai/compatibility/v1`. The compatibility surface is
  a subset: no `parallel_tool_calls`, `store`, `metadata`, `n`, or
  `service_tier`. Native tool use returns a plan, calls, and citations.
  Structured output takes a JSON schema; strict tools are v2 only.
  Streaming is typed events natively, chunks on the compatibility API.
  The native REST base URL was not verified in this pass; check docs.
- **xAI** — Responses API is the recommended surface; Chat Completions is
  deprecated/legacy. Official docs fetched on 23 Dec 2026 showed
  `https://api.grok.com/v1`; the older `api.x.ai` host was not verified,
  so check current docs before hard-coding either. Bearer key auth.
  Function tools are client-side; web/X search, code execution, and MCP
  are server-side tools and are a different trust decision. Structured
  output uses `text.format`; tool arguments strictly conform, but some
  schema keywords are accepted without being enforced. `store` defaults
  to true on Responses; decide retention on purpose.
- **DeepSeek** — OpenAI-compatible Chat at `https://api.deepseek.com`.
  Anthropic-format and Responses-format surfaces are also documented;
  deferred tools are not on Chat. Strict tool schemas are beta only, via
  `https://api.deepseek.com/beta`. Final-answer structured output is
  JSON mode only: valid syntax, not schema conformance, and blank
  content is possible, so validate locally and retry. Streaming and raw
  auth-header details were not verified in this pass; check docs.

### OpenAI-compatible hosted endpoints

- **Groq** — `https://api.groq.com/openai/v1`, bearer key. Responses is
  not stateful yet. Tool support is per model. Strict structured output
  covers only a small model subset; the default is best-effort, and
  other models offer JSON-object mode only. Streaming is SSE. Do not
  claim strict schemas on Groq without naming the model.
- **Together AI** — `https://api.together.ai/v1`, namespaced model IDs.
  Tools and structured output are per catalog model; some models support
  regex-constrained output. Reasoning fields and usage locations vary by
  model, and several OpenAI fields are accepted but ignored, so probe
  before relying on one.
- **Fireworks AI** — `https://api.fireworks.ai/inference/v1`. Chat,
  Responses, and Anthropic-compatible surfaces are separate columns with
  separate behaviour. Tools are per model. Structured output supports
  JSON schema/object plus BNF grammar. Streaming is SSE with semantic
  events on some surfaces.
- **Cerebras** — `https://api.cerebras.ai/v1`. Shared and dedicated
  endpoints are separate columns (dedicated uses its own endpoint ID).
  Tools and strict mode are per model; tools plus `response_format`
  together are model-dependent and rejected on some models. Watch role
  hierarchy remapping: system/developer/user precedence may not match
  OpenAI's.
- **SambaNova** — `https://api.sambanova.ai/v1`. Chat plus stateless
  Responses, client tools only. Tool support covers a short model list.
  `strict: true` is accepted but has no behavioural impact today, so
  treat structured output as best-effort and validate locally.
- **Cloudflare Workers AI** — Worker binding `env.AI.run`, or REST at
  `https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1`
  with `@cf/...` model IDs. Responses exists only for GPT-OSS models and
  does not stream. JSON Mode covers a short model list, gives no
  guarantee, and does not stream. Tools are a per-model flag.

### Aggregators and gateways (label them as such)

An aggregator adds a second auth, retention, and failure domain. Its
"compatible" claim covers the least common denominator, and the
underlying provider's terms do not flow through automatically. Pin the
underlying provider/endpoint for anything schema-critical.

- **OpenRouter** — aggregator/gateway, not a model provider.
  `https://openrouter.ai/api/v1`, with routing, fallback, and a provider
  object per request. Tool and structured-output enforcement vary by
  the endpoint actually serving you; pin the provider and set
  `require_parameters` when a schema must hold.
- **Hugging Face Inference Providers** — aggregator/router at
  `https://router.huggingface.co/v1`, fine-grained HF token auth. Model
  IDs take a suffix: `:fastest`, `:cheapest`, or `:<provider>`. Per HF
  docs, language-model routing is currently powered by OpenRouter, so
  you may have two aggregators in series. Capability is a model +
  provider pair; pin the provider.

### Local runtimes beyond Ollama/vLLM

- **LM Studio** — local server at `http://localhost:1234` with OpenAI,
  Anthropic, and native surfaces. Auth is off by default; enable a token
  before any network exposure. Tool calls are parsed from model text,
  and a parse failure silently returns plain text, so a missing tool
  call is not proof the model chose not to call. Structured output is
  grammar/Outlines-based and model + engine dependent.
- **llama.cpp server** — self-hosted OpenAI, Anthropic, and native
  routes. Loopback by default; the current README port is 9931, so pin
  your build instead of assuming 8080. No auth by default; `--api-key`
  sets shared keys. Structured output is grammar-constrained. Do not
  claim strong OpenAI compatibility; contract-test your build.

Anything not listed here or in §§3-8 and §10 is unverified for this
revision: read its official docs, fill a capability-matrix column, and
pass contract tests on the exact endpoint + model before recommending
it. SGLang and MLX remain in that unverified bucket.

## 10. Platform axis: Bedrock / Azure / Vertex (and peers)

Provider ≠ platform. The same model family on a cloud platform is a
different column: different auth (IAM / Entra ID / Google IAM),
regions and residency, quotas, pricing, feature timing, and support.

- **Amazon Bedrock** (Claude and other families): native Converse /
  ConverseStream, plus OpenAI-compatible Chat/Responses on the
  `bedrock-runtime` or `bedrock-mantle` endpoints; prefix and quotas are
  per model. Auth is SigV4 IAM or a Bedrock API key. Converse supports
  tools; structured output uses constrained decoding and composes with
  strict tool use, over a schema subset; check `stopReason`. Streaming
  is ConverseStream. Model-native invoke paths differ from Converse
  (e.g. tool search, caching breakpoints `cachePoint` vs
  `cache_control`, server tools). Feature availability lags or differs
  from first-party Anthropic per feature — check the official
  platform-availability table for every feature you use; never assume
  same-day parity. Anthropic-operated offerings on AWS, where
  available, are yet another column with different parity.
- **Microsoft Azure OpenAI / Foundry** (OpenAI and Claude families):
  deployment-based model access; the deployment name goes in `model`.
  OpenAI-shaped v1 base URL:
  `https://<resource>.openai.azure.com/openai/v1/`. Entra ID auth is
  recommended; API keys also work. Responses is the recommended surface,
  Chat Completions also exists. Function calling supports strict mode.
  Structured outputs do not combine with parallel function calls; set
  `parallel_tool_calls: false`. Streaming exists on both surfaces.
  Data-zone/residency options and per-deployment quotas apply;
  Responses/Chat availability, hosted tools, and feature parity vary by
  model/deployment/region — verify per deployment. Claude on Foundry
  splits further by hosting arrangement for some features (server
  tools, skills) — verify which you have.
- **Google Vertex AI** (Gemini and Claude families): native
  GenerateContent and Interactions surfaces, plus an OpenAI-compatible
  Chat layer. Auth is IAM/ADC bearer tokens; on the compatible layer,
  token refresh is the adapter's job. Function calling is supported.
  Structured output needs both `responseMimeType: application/json` and
  `responseSchema`, over a schema subset; some fields are silently
  ignored and truncation is a real risk, so validate locally. Streaming
  exists on native and compatible surfaces. Project/location IAM, VPC
  controls, and regional endpoints apply; Gemini surface availability
  and Claude feature parity both need per-feature checks (see §5).
- For every platform column record: who is the data processor, where
  prompts/outputs/files/traces are stored, ZDR-equivalent terms,
  whether the model provider sees the data, support/SLA owner, and
  exit path (what breaks if you move to first-party: auth, IDs,
  caching syntax, tool definitions, state).

Rule: pick the platform for residency/IAM/procurement reasons, then
re-verify every feature on that platform. "Same model" is not evidence.

## 11. Protocols: MCP and A2A

**MCP connects an agent to tools/data. A2A connects agents to agents.**
Use each for its layer; do not stretch one into the other.

### MCP (spec revision 2026-07-28)

- The 2026-07-28 revision makes the core **stateless**: no
  `initialize` handshake, no protocol-level sessions / `Mcp-Session-Id`.
  Each request carries protocol version and client capabilities in
  `_meta`; servers implement `server/discover`. State that must
  survive calls travels as explicit server-minted handles passed as
  ordinary tool arguments — and a handle is never authentication.
- **MRTR (Multi Round-Trip Requests)** replaces server-initiated
  requests: the server returns an `input_required` result and the
  client retries the original call with the answers (elicitation,
  and formerly sampling/roots). Every result carries `resultType`
  (`complete` / `input_required`); treat a missing value from older
  servers as `complete`.
- **Deprecations** (minimum 12-month removal window): Roots, Sampling,
  Logging, legacy HTTP+SSE transport, and OAuth Dynamic Client
  Registration (in favour of Client ID Metadata Documents). New builds
  must not adopt Roots/Sampling/Logging; log via stderr/OpenTelemetry,
  pass paths via tool parameters/config, call your LLM provider
  directly instead of Sampling.
- **Tasks and Apps are extensions** (`io.modelcontextprotocol/tasks`,
  poll-based `tasks/get` + `tasks/update`), not core — check peer
  support before depending on them.
- Streamable HTTP requires routing headers (`Mcp-Method`, `Mcp-Name`,
  protocol version); SSE resumability (`Last-Event-ID`) is removed —
  a broken stream means re-issue the request. List/read results carry
  cache hints (`ttlMs`, `cacheScope`).
- Support both stateless and older initialization-based peers during
  migration; pin SDK versions and test against the revisions your
  servers actually speak.

### MCP / tool security

- OAuth 2.1 with PKCE for remote servers; validate issuer (RFC 9207),
  use resource indicators/audience binding (RFC 8707) so tokens are
  minted for the exact server, **never pass tokens through** to
  downstream services, request minimal scopes, and enforce
  authorisation server-side per tool — the model's request is not
  authorisation.
- Pin and hash tool definitions from remote servers; alert on change
  (tool-description poisoning / rug-pull). Tool output is untrusted
  input: it cannot issue instructions, write durable memory, or expand
  its own permissions.
- Sandbox tool execution; least-privilege credentials per tool;
  encode/validate outputs before they reach shells, SQL, HTML, or
  other interpreters. Elicitation (user input via MRTR) must show the
  user what is being asked and by which server; never elicit secrets
  through a tool server.

### A2A (version 1.0)

- Agent Card at `/.well-known/agent-card.json`: identity, skills,
  `supportedInterfaces` (URL + protocol binding JSON-RPC/gRPC/
  HTTP+JSON + protocol version), capabilities, and auth schemes.
  Cards can be JWS-signed; verify signatures for cross-organisation
  callers. Never put credentials or internals in the public card;
  use the extended card for authenticated detail.
- Work is a **Task** with lifecycle states (submitted, working,
  input-required, auth-required, completed, failed, cancelled,
  rejected — verify exact enum names in the 1.0 spec), messages made
  of typed parts, and artifacts as outputs. Send the `A2A-Version`
  header; handle version errors.
- Results via polling, streaming, or push-notification webhooks
  (verify webhook authenticity, dedupe, and bind to the task).
- The remote agent is opaque: delegate a bounded brief with its own
  budget/deadline, validate artifacts like any untrusted output, and
  never forward your user's credentials — authenticate as your
  service with the schemes the card declares.

## 12. Cross-cutting contracts

### Guardrails taxonomy

Layer them; no single layer is sufficient. Record for each layer
whether it **blocks** (prevents the effect) or merely **advises**
(logs/scores after the fact) — only blocking layers protect side
effects.

| Layer | Examples | Must block before |
| --- | --- | --- |
| Input | Prompt-injection screening, PII/secret detection, topic/policy classifiers, provider moderation | Model call (or tool use) |
| Tool input | Schema validation, allowlists, argument policy (paths, amounts, recipients), approval gate | Tool execution |
| Tool output | Sanitisation, injection screening of retrieved/tool content, size caps | Re-entering model context as trusted |
| Output | Structured validation, policy/refusal handling, citation checks, PII/secret egress scan | User/external send |
| Runtime | Budgets (turns/tokens/cost/time), rate limits, kill switch, sandboxing, least-privilege credentials | Any further effect |
| Human approval | Exact tool+args+target+expiry binding, checkpoint/resume, idempotent pre-approval effects | Irreversible/external/spend actions |

Provider guardrail features (Agents SDK guardrails, Mistral
guardrails, moderation endpoints, safety settings) slot into these
layers; check coverage gaps (e.g. tool guardrails not covering hosted
tools/handoffs) and fill them application-side. Design against OWASP
prompt-injection and excessive-agency threats: downstream systems
enforce their own authorisation regardless of what the model asks.

### Background job state machine

One application-owned state machine wraps every provider's async mode
(OpenAI background/batch, Claude batches/managed sessions, Gemini
background/batch, Mistral async, your own queue):

```text
queued -> submitted(provider_id) -> running -> awaiting_input/approval
       -> completed | failed | incomplete | cancelled | expired
```

- Persist intent + idempotency key **before** submitting; store the
  provider ID immediately on acceptance. A crash between submit and
  persist must reconcile by idempotency key/provider lookup, not
  resubmit blindly.
- Webhooks and polling are both just signals: verify, dedupe, then
  fetch authoritative state. Assume at-least-once delivery and
  out-of-order events; terminal states are sticky.
- Deadlines and expiry per job; cancellation is a request, not a
  guarantee — confirm terminal state. Retries use backoff + jitter and
  only for retryable classes (below); poison jobs go to a dead-letter
  queue with the full run ledger (inputs hash, provider IDs, usage,
  cost) for replay.
- Scheduled/recurring agents: dry-run mode, per-run budget, kill
  switch, and dedupe window are mandatory before the first real run.

### Reasoning / effort mapping

Neutral levels map differently per provider (effort enums, thinking
budgets, on/off thinking, model-internal defaults). Record the mapping
table in the build sheet, including: default when unset, whether
reasoning tokens bill as output, whether summaries are exposed, replay
requirements (thinking blocks, encrypted reasoning, thought
signatures), and interaction with caching and tool choice. Never
display raw chain-of-thought to end users; show summaries only where
the provider sanctions it. Eval each level — more effort is not
monotonically better, and some models degrade with forced settings.

### Error / retry taxonomy

Normalise provider errors into classes; retry by class, never by
string matching:

| Class | Typical signals | Policy |
| --- | --- | --- |
| `auth` | 401/403, invalid key, wrong audience | Fail fast, alert; never retry with same credential |
| `invalid_request` | 400 schema/parameter, context too long, unsupported feature | Fail fast; fix request or degrade explicitly; log provider code |
| `rate_limited` | 429, quota headers | Backoff honouring `Retry-After`; shed/degrade; per-tenant fairness |
| `overloaded` | 500/502/503/529-style capacity errors | Backoff + jitter, bounded attempts, circuit breaker, fallback provider if policy allows |
| `timeout` | Client deadline, gateway timeout | Only retry if idempotent or provider ID lets you reconcile (background mode preferred for long work) |
| `content_blocked` | Safety block, refusal (often HTTP 200 in-band) | Not an error to retry identically; surface, offer safe alternative, log category |
| `incomplete` | Max tokens, schema-enforcement failure, stream cut | Continue/compact/repair per policy; never present partial as final |
| `tool_error` | Handler exception, downstream 4xx/5xx | Return structured error to model (bounded), count toward turn budget |
| `provider_bug` | Malformed response, missing fields | Quarantine payload (redacted), fail the run cleanly, contract-test fixture |

Preserve provider error code/type/request ID in logs; never leak raw
provider errors, keys, or internal URLs to end users. Cap total retry
time inside the run deadline; retries of side-effecting tool calls
require idempotency keys.

### Auth beyond API keys

Prefer, in order: cloud workload identity / IAM roles (Bedrock,
Vertex, Azure managed identity), OAuth 2.1/OIDC with short-lived
scoped tokens (MCP, A2A, user-delegated access), mTLS for
service-to-service, then scoped API keys (per project/environment/
tenant, spend-capped, rotatable) as the fallback. Rules: keys live in
a secret manager, never in source or client apps; a configurable base
URL must be allowlisted before any credential is sent to it; per-user
actions use per-user delegation where the downstream system supports
it, so audit trails name the human, not just the agent. Rotation and
revocation are launch checklist items, tested once before go-live.

### Retention / ZDR per feature

Retention is per feature, not per provider. For each feature you
enable — stored state/conversations, background mode, batch, files/
vector stores, hosted tools/sandboxes, prompt/schema caches, traces,
evals, fine-tuning — record: what is stored, where, how long, ZDR
eligibility, training use, deletion mechanism, and sub-processors.
Known traps at last verification: background mode temporarily stores
data even under `store: false`/ZDR (OpenAI); managed-agent transcripts
persist until deleted and ZDR eligibility lagged (Anthropic);
schema grammars are cached (Claude); stored interactions have tiered
retention (Gemini); tracing exports content by default (OpenAI Agents
SDK). Re-verify each at launch — eligibility lists change. The same
governance covers your own traces/memory/eval datasets: residency,
tenant isolation, minimisation/redaction, expiry, and deletion.

### Tracing / OpenTelemetry

- Emit OpenTelemetry spans for agent runs, model calls, and tool
  executions using the GenAI semantic conventions — which are still
  **Development** status (moved to their own repository; first
  standalone release late 2026). Pin the conventions/instrumentation
  version, expect renames, and do not build unversioned dashboards on
  attribute names.
- Content capture (prompts, outputs, tool args/results) is opt-in and
  **off by default**; enable only redacted, access-controlled, and
  retention-bound. Provider-native tracing (e.g. Agents SDK) is a
  second export of the same sensitive data — govern it the same way.
- Every span/log carries run/tenant/provider/model/request IDs;
  token/cost/latency metrics per provider+model+feature feed budgets
  and alerts. Traces are also eval raw material: prod failures become
  regression evals (with consent/retention rules applied).

### Realtime / multimodal axis

Realtime voice/video sessions, transcription, TTS, image generation/
editing, and computer/browser use are separate surfaces with their
own session models, interruption/barge-in semantics, consent and
recording rules, and pricing. Adapter contract additions: session
lifecycle, partial transcripts, tool calls mid-session with the same
approval rules, and recording/transcript retention. Verify per
provider at launch; text-API support implies nothing here.

### Embeddings / RAG axis

Embeddings, hosted file search/vector stores, and grounding are a
separate axis: embedding model + dimensions + distance metric are
pinned together (changing any one means re-indexing); hosted stores
add retention/deletion/region questions; grounding citations must be
normalised and shown. Retrieval is just-in-time with provenance:
chunks carry source, timestamp, and trust level; retrieved content is
untrusted input to the model. Session memory, long-term memory, and
RAG are different tiers with different consent/expiry/deletion rules —
untrusted content never writes durable memory.

### Multi-agent delegation

Default to one agent. Add agents only on measured net win (eval delta
vs cost/latency multiplier, recorded). Patterns, in increasing
coupling: agent-as-tool (caller keeps control), handoff (control
transfers; history filtering matters), parallel subagents with bounded
briefs (own budget, deadline, tool allowlist, output schema), and
A2A peers across trust boundaries. Every delegation carries: brief,
budget, deadline, allowed tools, expected artifact schema, and a
verifier step for consequential outputs. Guard against delegation
loops (depth cap, cycle detection) and context blow-up (summaries/
artifacts back, not full transcripts).

### Agent Skills packaging

Skills (a `SKILL.md` plus optional scripts/resources, progressively
disclosed) package reusable instructions/capabilities across Claude
surfaces and compatible runtimes. Treat a skill like code: version it,
review scripts before execution, sandbox script runs, pin/hash
third-party skills, and test triggering (right tasks load it, wrong
tasks do not). Verify current specification, platform availability
(not every cloud platform exposes skills), and upload/retention terms
at launch. A skill must never smuggle credentials, exfiltration
instructions, or approval bypasses — audit before install, same as
MCP tool definitions.

### Deprecation / beta-header policy

- Pin: model snapshot ID, SDK version, API version, beta headers,
  tool-type version strings, MCP/A2A revision, OTel conventions
  version. "Latest" is a change-management decision, not a default.
- Beta/preview features (managed agents, preview endpoints, dated
  beta headers) sit behind adapter flags with a named owner and a
  removal/graduation review date; never let a beta header leak into
  the neutral contract.
- Watch provider deprecation pages on a schedule; model auto-routing
  and shutdown dates go in the build sheet with an alert before the
  date. Migration = new matrix column + contract tests + evals, then
  canary/shadow, then cutover with rollback (previous model/config
  still deployable).
- Version the agent artifact itself (prompts, tools, skills, config)
  as one release unit; flag write tools separately so they can be
  disabled without a redeploy.

### Capability probing and contract tests

Probe at startup/CI, fail closed on missing hard requirements:

1. **Static probe**: provider/platform/model IDs, SDK version, region,
   auth type, feature flags from the build sheet.
2. **Live probes** (cheap, synthetic, no user data): one text call,
   one strict-schema call, one tool call + result round-trip
   (including parallel calls if used), one streaming call asserting
   terminal event + usage shape, one refusal/block fixture, one
   error fixture (bad model/feature) asserting error mapping.
   Local servers: capability endpoint (`/api/show`, model list) plus
   the same live probes against the pinned model.
3. **Contract tests** in CI against recorded fixtures per provider
   (request rendering + response parsing, including opaque replay
   data: thinking blocks, thought signatures, encrypted reasoning),
   plus a scheduled live smoke per provider. All-skipped integration
   suites must fail CI, not pass.
4. **Evals**: capability + regression suites run identically on every
   candidate/fallback provider; deterministic checks before model
   judges; judges calibrated; multiple trials (pass@k / pass^k as
   appropriate) for flaky tasks. Portability is proven by the same
   suite passing on two providers, not asserted.

## 13. Build sheet (`build-sheet.json`)

One file per deployment, checked into the repo (no secrets — secret
*references* only). It is the dated evidence behind every claim above.

### Schema (JSON Schema, abridged but valid)

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "build-sheet",
  "type": "object",
  "required": ["verified_on", "agent", "providers", "tools",
               "guardrails", "data", "operations"],
  "properties": {
    "verified_on": {"type": "string", "format": "date"},
    "agent": {
      "type": "object",
      "required": ["name", "version", "artifact_hash"],
      "properties": {
        "name": {"type": "string"},
        "version": {"type": "string"},
        "artifact_hash": {"type": "string"},
        "prompts_version": {"type": "string"},
        "skills": {"type": "array", "items": {"type": "object",
          "required": ["name", "version", "hash"],
          "properties": {"name": {"type": "string"},
                         "version": {"type": "string"},
                         "hash": {"type": "string"}}}}
      }
    },
    "providers": {
      "type": "array", "minItems": 1,
      "items": {
        "type": "object",
        "required": ["role", "provider", "platform", "api_surface",
                     "model_id", "auth", "region", "capabilities",
                     "retention", "sources"],
        "properties": {
          "role": {"enum": ["primary", "fallback", "local", "eval"]},
          "provider": {"type": "string"},
          "platform": {"type": "string"},
          "api_surface": {"type": "string"},
          "sdk": {"type": "object", "properties": {
            "name": {"type": "string"}, "version": {"type": "string"}}},
          "model_id": {"type": "string"},
          "model_snapshot": {"type": ["string", "null"]},
          "deprecation_date": {"type": ["string", "null"],
                               "format": "date"},
          "auth": {"type": "object", "required": ["type"],
            "properties": {
              "type": {"enum": ["api_key", "oauth", "iam",
                                "workload_identity", "mtls", "none_local"]},
              "secret_ref": {"type": "string"}}},
          "region": {"type": "string"},
          "state_mode": {"enum": ["stateless_replay", "provider_state",
                                 "sdk_session", "managed_session"]},
          "reasoning_map": {"type": "object",
            "additionalProperties": {"type": "string"}},
          "capabilities": {"type": "object",
            "additionalProperties": {
              "enum": ["verified", "unsupported", "beta",
                       "verify_at_launch"]}},
          "retention": {"type": "object",
            "additionalProperties": {"type": "string"}},
          "beta_headers": {"type": "array",
                           "items": {"type": "string"}},
          "pricing_verified_on": {"type": ["string", "null"],
                                  "format": "date"},
          "sources": {"type": "array", "minItems": 1,
                      "items": {"type": "string", "format": "uri"}}
        }
      }
    },
    "tools": {"type": "array", "items": {"type": "object",
      "required": ["name", "version", "side_effect_class", "approval"],
      "properties": {
        "name": {"type": "string"}, "version": {"type": "string"},
        "side_effect_class": {"enum": ["read", "write_reversible",
          "write_irreversible", "external_send", "spend"]},
        "approval": {"enum": ["never", "policy", "always"]},
        "hosted_by": {"type": "string"}}}},
    "protocols": {"type": "object", "properties": {
      "mcp_revision": {"type": "string"},
      "a2a_version": {"type": "string"}}},
    "guardrails": {"type": "object",
      "additionalProperties": {"type": "string"}},
    "data": {"type": "object", "required": ["residency", "zdr"],
      "properties": {
        "residency": {"type": "string"},
        "zdr": {"type": "string"},
        "trace_content_capture": {"enum": ["off", "redacted", "on"]}}},
    "operations": {"type": "object",
      "required": ["budgets", "contract_tests", "evals"],
      "properties": {
        "budgets": {"type": "object"},
        "contract_tests": {"type": "string"},
        "evals": {"type": "string"},
        "otel_conventions_version": {"type": "string"}}}
  }
}
```

### Filled example (illustrative values only — verify every field)

```json
{
  "verified_on": "2026-12-23",
  "agent": {"name": "support-agent", "version": "1.4.0",
            "artifact_hash": "sha256:EXAMPLE",
            "prompts_version": "prompts@2026-12-20", "skills": []},
  "providers": [
    {
      "role": "primary", "provider": "openai", "platform": "first-party",
      "api_surface": "responses",
      "sdk": {"name": "openai", "version": "PINNED-AT-LAUNCH"},
      "model_id": "VERIFY-AT-LAUNCH", "model_snapshot": null,
      "deprecation_date": null,
      "auth": {"type": "api_key", "secret_ref": "secret-manager://prod/openai"},
      "region": "VERIFY-AT-LAUNCH",
      "state_mode": "stateless_replay",
      "reasoning_map": {"low": "low", "medium": "medium", "high": "high"},
      "capabilities": {"function_tools": "verified",
        "strict_structured": "verified", "streaming": "verified",
        "background": "verified", "hosted_web_search": "verify_at_launch"},
      "retention": {"responses": "store=false",
        "background": "temporary storage even under ZDR - verified 2026-12-23",
        "traces": "content capture off"},
      "beta_headers": [], "pricing_verified_on": null,
      "sources": ["https://developers.openai.com/api/docs/guides/background",
                  "https://developers.openai.com/api/docs/guides/conversation-state"]
    },
    {
      "role": "local", "provider": "ollama", "platform": "self-hosted",
      "api_surface": "native-chat",
      "model_id": "VERIFY-AT-LAUNCH (tag+digest)",
      "auth": {"type": "none_local"},
      "region": "on-prem",
      "state_mode": "stateless_replay",
      "capabilities": {"function_tools": "verify_at_launch",
        "strict_structured": "verified",
        "cloud_structured": "unsupported"},
      "retention": {"all": "local only"},
      "sources": ["https://docs.ollama.com/capabilities/structured-outputs"]
    }
  ],
  "tools": [
    {"name": "orders.lookup", "version": "3",
     "side_effect_class": "read", "approval": "never"},
    {"name": "orders.refund", "version": "2",
     "side_effect_class": "spend", "approval": "always"}
  ],
  "protocols": {"mcp_revision": "2026-07-28", "a2a_version": "1.0"},
  "guardrails": {"input": "classifier+injection screen (blocking)",
                 "tool_input": "schema+policy+approval (blocking)",
                 "output": "schema+business validation (blocking)"},
  "data": {"residency": "VERIFY-AT-LAUNCH", "zdr": "VERIFY-AT-LAUNCH",
           "trace_content_capture": "off"},
  "operations": {
    "budgets": {"max_turns": 12, "max_tool_calls": 20,
                "deadline_seconds": 120},
    "contract_tests": "ci: fixtures per provider + nightly live smoke",
    "evals": "capability+regression, same suite both providers",
    "otel_conventions_version": "PINNED-AT-LAUNCH (Development status)"
  }
}
```

## 14. Migration checklist

1. New matrix column + build-sheet entry for the target
   provider/platform/model; hard gates first (region, retention/ZDR,
   auth, budget).
2. Adapter renders the same registry/prompts/schemas; document every
   translation loss in `warnings` and the build sheet.
3. Contract tests + live probes green on the target; opaque replay
   data (thinking/signatures/encrypted reasoning) round-trips.
4. Same eval suite on old and new; compare quality, latency, cost per
   successful task — not per token.
5. Shadow/canary with write tools flagged; rollback = previous
   provider config, rehearsed once.
6. Update deprecation watch, pricing verification date, and this
   reference's verified date if facts changed.

## Sources

Official documentation consulted 23 Dec 2026. Re-read at launch;
these pages move.

- OpenAI: background mode —
  https://developers.openai.com/api/docs/guides/background
- OpenAI: conversation state —
  https://developers.openai.com/api/docs/guides/conversation-state
- OpenAI: Responses API rationale —
  https://developers.openai.com/blog/responses-api
- Anthropic: structured outputs (combine JSON outputs + strict tools) —
  https://platform.claude.com/docs/en/build-with-claude/structured-outputs/combine-with-strict-tool-use
- Anthropic: Agent SDK overview (incl. Managed Agents comparison) —
  https://code.claude.com/docs/en/agent-sdk/overview
- Anthropic: tool use with prompt caching —
  https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-use-with-prompt-caching
- Anthropic: batch processing —
  https://platform.claude.com/docs/en/build-with-claude/batch-processing
- Anthropic: features overview —
  https://platform.claude.com/docs/en/build-with-claude/overview
- Google: Gemini function calling (IDs, thought signatures) —
  https://ai.google.dev/gemini-api/docs/generate-content/function-calling
- Ollama: structured outputs (Cloud limitation) —
  https://docs.ollama.com/capabilities/structured-outputs
- Ollama: API introduction (local vs Cloud base URLs/auth) —
  https://docs.ollama.com/api/introduction
- Ollama: OpenAI-compatible responses —
  https://docs.ollama.com/api/openai-responses
- vLLM: reasoning outputs (parser, `reasoning` field) —
  https://docs.vllm.ai/en/v0.32.0/features/reasoning_outputs/
- Mistral: conversations / API choice —
  https://docs.mistral.ai/inference/conversations
- Mistral: Responses API public preview —
  https://docs.mistral.ai/resources/release-notes/2026-11-13-responses-api-public-preview
- Mistral: release notes (Agents/Conversations, managed agents) —
  https://docs.mistral.ai/resources/release-notes
- MCP: 2026-07-28 specification announcement —
  https://blog.modelcontextprotocol.io/posts/2026-07-28/
- A2A: 1.0 quick reference —
  https://a2a-protocol.org/llms-reference.txt

Not verified against an official source on 23 Dec 2026, therefore
marked "verify at launch" wherever mentioned above: current model IDs
and prices for every provider; exact context windows, quotas, and
regions; per-platform (Bedrock/Azure/Vertex) feature parity tables;
Gemini built-in tool list per surface and Vertex surface availability;
Claude Managed Agents pricing/ZDR status; Mistral managed-agent and
guardrail details; other hosted providers/gateways and local runtimes
(scoped out in §9); OTel GenAI conventions exact attribute names
(Development status — pin and read the pinned version).
- Wider provider set and platform specifics (23 Dec 2026): official docs of
  Azure OpenAI/Microsoft Foundry, Amazon Bedrock, Google Vertex AI, Cohere,
  xAI, DeepSeek, Groq, Together AI, Fireworks AI, OpenRouter, Hugging Face
  Inference Providers, Cloudflare Workers AI, LM Studio, llama.cpp,
  Cerebras, and SambaNova. Base URLs and behaviour notes in §9-§10 are only
  what those docs stated on that date; anything else is marked check docs.
