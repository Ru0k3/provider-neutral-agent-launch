# Structured Output and Tool Calling Across Providers

Read when: wiring structured output or tool calls for a specific provider, or debugging schema/tool wire shapes.

Last checked: 23 Dec 2026, against the official provider and MCP docs listed at the end. Provider APIs change often. Re-check the exact model, API surface, and SDK version before you ship, and record what you checked in the build sheet. Nothing here is a promise that a given model supports a feature — support is per model and per API, not per brand.

Use this guide when an agent must return data a program can validate, or must act through typed tools. Keep one neutral contract in your application. Let each adapter translate that contract to the provider's wire format, and translate the reply back. The core loop should never see `tool_use` blocks, `function_call` items, thought signatures, or `format` fields directly — but the adapter must preserve them where the provider requires it (see "Preserving provider blocks").

Two rules run through everything below:

1. **Strict output is shape, not truth.** A schema can guarantee fields and types. It cannot guarantee the values are correct, the IDs exist, or the action is allowed. Validate anyway, every time, in your own code.
2. **A tool call is a request, not permission.** The model proposes. Your code authorizes, validates, and executes — or refuses.

## Structured output versus tool calling

These solve different problems. Do not use one as a hack for the other.

| | Structured output | Tool calling |
|---|---|---|
| Job | Shape the model's final answer for your program | Let the model ask your program to do something |
| Typical use | Extraction, classification, a plan, a report, UI data | Read a database, search, send a message, create a ticket |
| Result goes to | Your code, as the run's outcome | Back to the model as a tool result, then the model continues |
| Failure to plan for | Refusal, truncation, schema-valid but wrong values | Unknown tool, bad arguments, tool timeout, duplicate or unsafe action |

You can combine them: tools gather facts during the run, and a structured schema shapes the final answer. Several providers support that combination directly; where they do not, run the tool loop first and make a final structured call with the gathered facts. Say which pattern you used in the build sheet, because the failure modes differ.

Avoid the old pattern of forcing a tool call just to get JSON. Where a provider has a real structured-output feature, use it. Forced tool choice is rejected by some current models and thinking modes (see the tool-choice table), so a design that depends on forcing breaks on upgrade.

## Provider map

One row per provider family. "Strict" below means the provider constrains generation to the schema, not that it merely asks nicely in a prompt. JSON mode (`json_object`, `format: "json"`) only promises parseable JSON, never your schema.

| Provider | Structured final answer | Strict tool arguments | Tool call / result shape | Watch out |
|---|---|---|---|---|
| OpenAI (Responses API; Chat Completions also supported) | `text.format` with `type: "json_schema"`, `name`, `schema`, `strict: true`. Chat Completions uses `response_format` with the same `json_schema` object. SDK parse helpers accept Pydantic/Zod models. | `strict: true` on the function tool. In Responses, omitting `strict` tries to normalize to strict and may fall back to best-effort; in Chat Completions the default is non-strict. Set it explicitly. | `function_call` output items with `call_id` and JSON-string `arguments`; you reply with `function_call_output` items keyed by `call_id`. Reasoning items returned with tool calls must be passed back with the outputs. | Refusals arrive as a `refusal` content part, outside the schema. Incomplete responses (`status: "incomplete"`) can hold cut-off JSON. Fine-tuned models lose strict mode when they emit parallel calls, and their cached schemas are not zero-data-retention eligible. |
| Anthropic Claude (Messages API) | `output_config.format` with `type: "json_schema"` and a `schema`. The JSON arrives inside a normal `text` block. SDK parse helpers (Pydantic/Zod) send this for you and validate the reply. The older top-level `output_format` parameter is deprecated; do not send it in new code. | `strict: true` on the tool definition, next to `name`, `description`, `input_schema`. Guarantees hold when the stop reason is `tool_use`. | `tool_use` content blocks (`id`, `name`, `input`); you reply with `tool_result` blocks (`tool_use_id`, `content`, optional `is_error`) in a user message. Preserve the whole assistant message, including thinking blocks, when you continue. | Check `stop_reason` before parsing: `refusal` and `max_tokens` replies may not match the schema. On some newer models a strict call that cannot match can end with `schema_enforcement_failed`, or return fewer calls than expected — discard that response, do not run its calls. Enum/const casing is not guaranteed; normalize only against the known enum set and reject anything that does not match exactly one member. |
| Google Gemini (Interactions API for new work; `generateContent` still supported) | Interactions: `response_format` with a JSON schema (SDKs accept Pydantic/Zod). `generateContent`: `response_mime_type: "application/json"` plus `response_schema` (Gemini's schema dialect) or `response_json_schema` (standard JSON Schema) — not both. | No separate strict flag. Function declarations carry JSON Schema parameters, and the `validated` calling mode is the schema-adherence mode. Still validate arguments yourself. | Function-call parts/steps with name and args; you return function-response parts. Gemini 3 models attach thought signatures and call IDs that must round-trip unchanged (see below). | The two APIs name the same concepts differently (`response_format` vs `responseSchema`, `tool_choice` modes in lower vs upper case). Pick one API per adapter and do not mix field names. Safety blocks and finish reasons can replace the expected JSON. |
| Ollama (native API, local) | `format` on `/api/chat`: `"json"` for JSON mode, or a JSON Schema object for structured output. Also available through its OpenAI-compatible API via `response_format`. Putting the schema in the prompt as well helps the model fill fields sensibly. | No strict flag. Tool support depends on the model having the `tools` capability; check `/api/show` instead of assuming. | `message.tool_calls` with function name and arguments; you append the assistant message, then one `role: "tool"` message per result (native API names the tool with `tool_name`). | **Local only for structured outputs: Ollama's cloud currently does not support them.** A schema that works locally can be silently ineffective on a cloud model, so the adapter must know which one it is talking to and fail loudly or fall back explicitly. Small local models also follow schemas less reliably — validate and budget repairs. |
| Mistral | `response_format` with `type: "json_schema"`, or the SDK parse helper with a Pydantic/Zod model (`client.chat.parse`). `json_object` is JSON mode only. Note the SDK prepends a schema instruction to the system prompt. | No documented strict flag equivalent to OpenAI/Claude; treat arguments as best-effort and validate. | OpenAI-shaped `tool_calls` with `id`, function name, and JSON-string arguments; reply with `role: "tool"` messages keyed by `tool_call_id`. Parallel calls are supported but may return in any order. | `tool_choice: "any"` forces a call (OpenAI calls this `"required"`). Mistral documents a maximum of 128 tools per request, and tool descriptions count toward tokens. JSON mode does not guarantee schema adherence. |
| OpenAI-compatible endpoints (self-hosted servers, gateways, other vendors) | Whatever that server actually implements: some accept `response_format`/`json_schema`, some ignore unknown fields, some only do JSON mode. | `strict` may be honored, ignored, or rejected. Never assume. | Usually Chat-Completions-shaped `tools`/`tool_calls`, with variations in streaming chunks, usage fields, and error bodies. | "OpenAI-compatible" describes an interface, not identical behavior. Probe the exact server + model pair with contract tests (below), record the result, and degrade explicitly — for example prompt-for-JSON plus validation and bounded repair, labelled as non-strict in run metadata. |

## Write one portable schema

Author schemas in the intersection of what providers accept, then let adapters transform. A schema that only works on one provider is a migration cost you chose on purpose; note it in the build sheet.

Portable subset rules:

- Root is an object. Wrap lists: `{"items": [...]}` instead of a bare array.
- Every object sets `additionalProperties: false` and lists **every** property in `required`. This is mandatory for OpenAI strict mode and Claude structured outputs, and harmless elsewhere.
- Optional means nullable, not absent: `"type": ["string", "null"]`, and if the field has an `enum`, include `null` in the enum too. Tell the model in the description when to return `null`, or it will invent a value to fill the field.
- Use basic types, `enum`, `const`, nested objects, arrays with `items`, and `anyOf` for unions. Prefer a discriminated union (a `kind` enum plus per-kind fields) over clever composition.
- Keep nesting shallow and property counts modest. Providers cap schema size, nesting depth, and enum counts; a schema near one provider's cap will fail on another.
- Put meaning in `description` on every field: what it is, its format, an example, and when it is `null`. The grammar constrains shape; descriptions are how the model knows what belongs in the shape.
- Give the model an honest exit. For extraction from user input, add a field such as `found: boolean` or a `status` enum (`"ok"`, `"not_found"`, `"unclear"`). Without one, a strict schema forces the model to hallucinate values for input that does not fit.
- Do not rely on key order. Some providers emit required fields first or reorder; read fields by name.

Avoid in portable schemas (support varies, some providers reject the request, others accept and ignore — both are bad surprises):

- `oneOf`, `not`, `allOf` composition, `if`/`then`/`else`, `dependentRequired` — OpenAI strict rejects several of these; Claude rejects `oneOf` and `not`. Use `anyOf`.
- Numeric and string constraints (`minimum`, `maximum`, `multipleOf`, `minLength`, `maxLength`, `pattern`, most `format` values) as enforcement. Claude does not support several and may reject a raw schema that contains them; other providers enforce a subset. Keep the constraint in your validator and mention it in the field description. If an SDK helper strips constraints into descriptions for you, that is fine — your validator still checks the original.
- Recursive schemas and external `$ref`. OpenAI supports recursion and `$defs`; Claude does not support recursive schemas or external refs. Inline small reuse, or cap depth explicitly.
- Free-form maps (objects with arbitrary keys). `additionalProperties: false` makes them inexpressible in strict modes. Model them as an array of `{key, value}` objects.
- `propertyOrdering` and other vendor extensions in the neutral schema. Add them in the adapter if you need them.

### Dialect differences and transforms

The same neutral schema needs small, mechanical changes per provider. Do them in one transform function per adapter, with tests, never by hand-editing copies:

| Difference | Transform |
|---|---|
| Gemini `generateContent` `response_schema` uses its own schema dialect (type names and a supported-keyword subset differ from standard JSON Schema) | Prefer `response_json_schema` or the Interactions `response_format` with standard JSON Schema. If you must use `response_schema`, convert types/keywords in the adapter and drop what it cannot express, keeping the full check in your validator. |
| OpenAI/Claude strict require all-required + `additionalProperties: false` | Already true if you follow the portable rules. The transform should assert it and fail at startup, not at request time. |
| Claude rejects or ignores some constraint keywords | Strip unsupported keywords for the wire schema; keep them in the neutral schema for validation. Log what was stripped in debug builds so nobody thinks the provider enforces it. |
| Ollama / compatible endpoints may accept the schema but enforce it weakly or not at all (cloud models: not at all) | Same wire schema, different trust level. Mark the adapter's guarantee as `strict`, `best_effort`, or `prompt_only` in run metadata, and size the repair budget accordingly. |
| Tool parameter schemas vs final-answer schemas | Same portable rules. A tool's parameters are an object schema; Claude calls it `input_schema`, OpenAI/Mistral/Ollama call it `parameters`, Gemini puts it in the function declaration. Only the envelope differs. |

Whatever the transform does, **validate the reply against the original neutral schema** — not the stripped wire version. The wire schema is a hint to the decoder; the neutral schema is your contract.

## Handle every outcome branch separately

A structured call can end in more ways than "valid JSON" and "error". Collapsing them into one retry path causes real damage: retrying a refusal wastes money and can look like pressure; parsing truncated JSON as if complete corrupts data; treating a schema error as a model failure hides a bug in your schema.

Check in this order, and give each branch its own handling, metric, and user-facing result:

| Branch | How you detect it | What to do |
|---|---|---|
| Transport / API error | HTTP error, timeout, connection failure | Error taxonomy below. Retry only the retryable classes, with backoff. |
| Schema rejected | 400 naming the schema or an unsupported keyword | This is your bug, not the model's. Do not retry unchanged. Fix the schema or the transform; alert in development, fail the run cleanly in production. |
| Refusal / safety block | OpenAI `refusal` part; Claude `stop_reason: "refusal"`; Gemini safety finish/block reason; equivalent fields elsewhere | Do not parse partial output as data. Surface the refusal (or a neutral message) to the caller. Do not auto-retry with reworded prompts to get around it. Record it as `refused`, distinct from `failed`. |
| Incomplete / truncated | OpenAI `status: "incomplete"` with a reason such as max output tokens or content filter; Claude `stop_reason: "max_tokens"`; Gemini/Ollama/Mistral length finish reasons | The JSON is cut off; never salvage-parse it into a record. Retry once with a higher output budget or a smaller ask (fewer items per call), or return a clear `incomplete` result. If it keeps truncating, the schema or task is too big for one call — split it. |
| Schema enforcement failure | Claude `schema_enforcement_failed`; a strict tool call that does not match or names an unknown tool | Discard the response. Do not run any tool calls in it, even ones that look fine. Retry within budget or fail cleanly. |
| Unparseable / schema-invalid | JSON parse error, or validation against the neutral schema fails | Bounded repair (below). Count it; a rising rate means the model, schema, or prompt changed. |
| Schema-valid but wrong | Business-rule validation fails (next section) | Not a formatting problem. Do not "repair" by asking the model to try again blindly; apply the business rule's own handling. |
| Valid | Parses, validates, passes business rules | Proceed. Store schema version and provider/model with the result. |

The same discipline applies inside the tool loop: a refusal or incomplete response mid-loop stops the loop. Tell the caller why it stopped instead of returning whatever partial state exists.

## Business-rule validation

Schema validation answers "is this the right shape?" Business validation answers "is this allowed, real, and consistent?" Only your code can answer the second. Examples:

- Referenced IDs exist and belong to the caller's tenant/account.
- Amounts, dates, and quantities are in range and consistent with each other (end after start, total equals line items, currency matches the account).
- Enum values are ones this user may use, not just ones the schema lists.
- The action is permitted for this principal, in this state (order not already shipped, ticket not closed).
- Extracted values actually appear in, or follow from, the source input — spot-check with deterministic rules where you can.

Run business validation before any write, and again inside the tool that performs the write (the tool must not trust that the loop checked). When it fails, return a structured error the model or caller can act on ("order 123 belongs to another account" is for your logs; the model gets "that order is not available"). Never leak cross-tenant details through error messages.

## Versioned schemas and bounded repair

Schemas are APIs. Treat them that way.

- Name and version every schema: `triage_result` v3, `create_ticket_args` v2. Store the version with each run and each stored record. Readers must handle older versions still in your database.
- Change compatibly where you can: adding a nullable field is usually safe; renaming, removing, or narrowing an enum is a new version. Remember strict modes make every field required, so "add an optional field" still changes what the model must emit.
- Generate the schema from one source (Pydantic, Zod, or a schema file) and generate types from the same source, so code and schema cannot drift. Add a CI check that fails when one changes without the other.
- Changing a schema can invalidate provider-side caches and prompt caches, and the first request with a new schema may be slower while the provider compiles it. Expect that on deploy; do not mistake it for an outage.
- Never put secrets or personal data in schema field names, enum values, or patterns. Schemas may be cached by providers separately from message content, with different retention.

Repair, when output is unparseable or schema-invalid:

1. Cap it: at most 1–2 repair attempts per call, inside the run's overall step and cost budget. Repair is a cost, not a loop to hide in.
2. Send back the validation errors in plain form (field, problem), not the whole raw output if it may contain sensitive content. Ask for a corrected object only.
3. Validate the repair from scratch, including business rules. A repaired object gets no shortcut.
4. If repair fails, return a typed failure (`invalid_output`) with the raw response stored safely for debugging (redacted, access-controlled, short retention). Never silently coerce: no guessing missing fields, no casting `"two"` to `2` for a write action, no dropping unknown fields from a payment instruction.
5. Track repair rate per provider/model/schema version. It is your early-warning signal for model or prompt drift.

For non-strict adapters (prompt-only JSON), the same rules apply with a larger expected failure rate. If repair rate is high, fix the schema, prompt, or model choice — do not raise the cap and hope.

## Designing tools the model can use well

Tool design is product design for a very literal user. Most "the model called the wrong tool" bugs are tool-surface bugs.

**Few, intent-level tools.** Expose operations at the level of the job ("find the customer's open orders"), not one wrapper per API endpoint (`get_user`, `list_orders`, `get_order`, `get_items`…). Consolidate sequences your code always runs together. Keep the initially available set small — OpenAI's guidance is to aim for fewer than 20 at the start of a turn and evaluate; Anthropic's tool-search docs note selection accuracy degrades as available tools grow into the dozens. Measure tool-selection accuracy on your eval set instead of trusting a number.

**Namespace by domain.** Prefix or group tools so similar operations are distinguishable: `crm_search_customers`, `billing_search_invoices`, `support_search_tickets` — not three tools all called `search`. Where the provider supports namespaces or deferred loading, use them; the neutral registry keeps the namespace as part of the tool's identity either way.

**Descriptions that say when, when not, and show an example.** A description is a prompt, not documentation for humans. For each tool write:

- What it does, in one sentence, with the domain in the first words (this also feeds tool search).
- When to use it, and when *not* to — name the neighbouring tool to use instead. This is the single highest-value line for selection accuracy.
- What each parameter means, its format, and an example value. Use enums and objects to make invalid states unrepresentable (`status: "open" | "closed"`, not two booleans).
- What it returns, including limits ("returns at most 20 orders, newest first; use `cursor` for more").
- One short example call for tools that are easy to misuse. Note: examples can hurt some reasoning models; evaluate with and without.

Do not make the model fill in arguments your code already knows (the current user, tenant, order in context). Bind those server-side. Every parameter you remove is a parameter the model cannot get wrong or be tricked into changing.

**Token-budgeted outputs.** Tool results are re-sent on every later turn, so verbose output taxes the whole run. Return high-signal fields only, cap list lengths, truncate long text with a marker and a way to fetch more, and prefer IDs plus summaries over full records. Set a per-tool output budget (characters or tokens) in the contract and enforce it in code, not by asking the tool nicely. If a result is large, store it and return a reference the next tool can use.

**Deferred loading and tool search.** When the catalog is large, do not load every schema up front. Keep a small core set always available and defer the rest:

- OpenAI: `tool_search` with `defer_loading` on rarely used functions and namespaces (supported on newer models; check the current docs for which).
- Claude: tool search server tools (regex and BM25 variants) with `defer_loading: true` on tool definitions; matching definitions are expanded into context on demand.
- Gemini: deferred tools contribute only name and description until loaded, where supported.
- Anywhere else: implement it yourself — a `search_tools(query)` tool over your registry that returns matching definitions, which the adapter adds to the next request.

Deferred is not the same as forbidden. A deferred tool is one search away, so authorization still applies at execution time, and tools a role must never use should not be in its catalog at all. Also keep names and descriptions searchable: domain and action words up front.

**Evaluate tool selection.** Keep an eval set of requests with the expected tool (or no tool) and expected arguments shape. Run it when you change descriptions, add tools, or switch models. Track wrong-tool, wrong-arguments, unnecessary-call, and missed-call rates separately; they have different fixes.

## The full tool contract

Every tool in the registry declares all of this, not just a name and schema. If a field does not apply, say so explicitly (`approval: never`, `pagination: none`) so a reviewer can tell "considered" from "forgotten".

| Field | What to decide |
|---|---|
| Name + namespace | Stable, unique, domain-prefixed. Renaming a tool is a breaking change for prompts, evals, and logs. |
| Description | When / when not / example, as above. Versioned with the tool. |
| Input schema | Portable-subset JSON Schema, versioned. Strict where the provider supports it. |
| Output shape | Fields returned, size budget, truncation behaviour, reference/cursor for more. |
| Read or write | Classify honestly. A "read" that triggers a sync, marks mail read, or starts a job is a write. |
| Auth scope | Which principal the tool acts as, what scopes/permissions it needs, and how tenant/user binding is enforced server-side. The model never supplies credentials or tenant IDs. |
| Approval | Never / always / above a threshold (amount, recipient count, destructiveness). What the approver sees: exact tool, arguments, target, and expiry (see approval interrupt below). |
| Timeout | Per-call deadline that fits inside the run's remaining budget. What happens on timeout: is the underlying operation cancelled, or might it still complete? |
| Retry | Whether the tool itself retries, and whether the loop may retry it. Only safe when idempotent. |
| Idempotency | Idempotency key strategy for writes (derived from run + step + arguments hash, or supplied by the caller), deduplication window, and what a duplicate returns — the original result, not a second execution. |
| Pagination | Cursor or offset, page size cap, stable ordering, how the model asks for the next page. |
| Rate limits | Per-user/run/tool limits, concurrency cap, and the error returned when exceeded. |
| Errors | Typed error codes the model can act on (below), which are retryable, and what detail is safe to show the model vs only log. |
| Audit | What is logged per call: run ID, tool, arguments (redacted), principal, approval record, result summary, latency, cost. Retention and who can read it. |
| Data handling | What data the tool may return into model context, redaction rules, and whether results may be stored in memory/traces. |

## The tool loop

The neutral loop, whatever the provider:

1. Send instructions, input, and the tool definitions available this turn.
2. Read the whole response — text, thinking, tool calls, refusals, citations — not just the first text field.
3. If there are no tool calls, handle the final answer (structured validation if a schema was requested).
4. For each tool call: check the name exists in this turn's registry, validate arguments against the neutral schema, run business/authorization checks, apply the approval gate, then execute with timeout and idempotency.
5. Return one result per call, keyed to that call, including for failures. A call with no result breaks most providers' next request and teaches the model nothing.
6. Repeat until final answer, refusal, or a budget stop. Report which one ended the run.

### Parallel calls and ordering

Models may request several calls in one turn. Design for it:

- Execute independent read calls concurrently; serialize writes unless you have proven they commute. When in doubt, run writes one at a time in the order received.
- One call failing must not cancel or hide the others. Return every result, each marked success or error, so the model can react to the full picture.
- Return results in the order the calls were received, matched by call ID where the provider has one. Some providers require exact ordering; all of them behave better with it. Mistral warns parallel calls may arrive in any order — match by `tool_call_id`, never by position alone.
- Claude: return all `tool_result` blocks together in one user message, with no text before them. Splitting results across messages degrades parallel behaviour.
- Duplicate calls in one batch (same tool, same arguments) are a known model quirk. Dedupe reads; for writes, idempotency keys make the second call return the first result.
- You can forbid parallel calls where correctness needs it: OpenAI `parallel_tool_calls: false` (zero or one call per turn), Claude `disable_parallel_tool_use: true` inside `tool_choice`. Note fine-tuned OpenAI models lose strict mode on parallel calls — another reason to validate anyway.

### tool_choice mapping

Neutral modes: `auto` (model decides), `required` (must call something), `named` (must call this tool), `none` (no calls this turn), `subset` (only these tools may be called).

| Neutral | OpenAI | Claude | Gemini | Mistral | Ollama / compatible |
|---|---|---|---|---|---|
| `auto` | `"auto"` | `{"type": "auto"}` | `auto` / `AUTO` | `"auto"` | Default behaviour; no portable forcing field |
| `required` | `"required"` | `{"type": "any"}` | `any` / `ANY` (narrow with allowed function names) | `"any"` | Not reliably supported; enforce in your loop |
| `named` | `{"type": "function", "name": ...}` | `{"type": "tool", "name": ...}` | `any` + allowed names restricted to one | Function object form where supported; otherwise `"any"` + loop check | Not reliably supported; enforce in your loop |
| `none` | `"none"` | `{"type": "none"}` | `none` / `NONE` | `"none"` | Omit tools from the request |
| `subset` | `allowed_tools` form (keeps the tool list, and prompt cache, stable) | Send only the subset, or defer the rest | Allowed function names | Send only the subset | Send only the subset |

Provider rejections to design around:

- Forced modes (`required`/`named`, Claude `any`/`tool`) are rejected with a 400 by some current Claude models, and are incompatible with manual extended thinking (only `auto`/`none` work there). A forced call also skips thinking where it is accepted. So: never make correctness depend on forcing. Prefer `auto` plus an application gate — expose only the prerequisite tool first, withhold dependent tools until its result validates, and reject out-of-order execution in code.
- Forcing a tool that is not in the request, or `required` with no tools, is a client error on providers that support forcing. Validate your own mapping before sending.
- Changing `tool_choice` between turns can invalidate prompt caches (documented for Claude; `allowed_tools` exists on OpenAI partly to avoid this). Keep it stable within a run where you can.
- Gemini's `validated` mode is about schema adherence, not forcing; do not map neutral `required` to it.
- Where forcing is unsupported, the loop enforces the requirement: if the model answers without the required call, that is a typed run failure or one bounded re-ask — not silent acceptance.

### Strict tool schemas

Turn strict on wherever the provider offers it (OpenAI function `strict: true`, Claude tool `strict: true`), with portable-subset schemas. Then validate anyway, because strict has edges: parallel fine-tuned calls, enforcement-failure responses, enum casing, non-strict fallbacks when a schema cannot be normalized, and every provider without a strict mode. Check the effective strictness the provider reports back where it reports one, and record it. An unknown tool name or schema-invalid arguments from any provider is a tool error returned to the model (so it can correct itself) for read tools, and a hard stop for write tools if there is any doubt about intent.

### Budgets and stop conditions

Every run has hard limits, enforced by your code, not by prompt:

- Max steps (model turns) and max total tool calls. Count each call in a parallel batch before running any of them.
- Wall-clock deadline for the whole run; per-tool timeouts fit inside what remains.
- Token/cost budget per run and per user. Tool definitions and results count toward it.
- Max repair attempts and max consecutive tool errors. A model retrying the same failing call is a loop, not progress — detect repeated identical calls and stop.
- A kill switch per tool and per agent, checked before execution, for incident response.

When a budget stops the run, return a typed `budget_exceeded` result saying which budget, with partial progress clearly marked as partial. Never present a cut-off run as a completed one. Where a provider offers its own cap (for example OpenAI `max_tool_calls` for built-in tools in a response), use it as a second belt, not the only one.

### Approval interrupt

For writes that need a human yes:

- Pause the run durably: checkpoint state (history including provider blocks, pending call, budgets spent) so approval can arrive minutes or days later, after a deploy, without re-running earlier steps. Effects before the interrupt must be idempotent, because resume may replay.
- Bind the approval to the exact action: tool name, full arguments, target, requesting principal, and an expiry. If arguments change after approval, that is a new action needing new approval. Show the approver a human-readable rendering of exactly that.
- On approve, execute once with the idempotency key from the checkpoint. On deny or expiry, return a tool result saying so, and let the model respond to the user — do not silently drop the call.
- Approval is not authorization. The tool still checks the principal's permissions at execution time; permissions may have changed while waiting.
- Record who approved, when, and what they saw, in the audit log.

### Preserving provider blocks

Neutral history is for your code. Provider history must round-trip what the provider sent, or the next request fails or the model loses its reasoning thread. The adapter stores the raw provider turn alongside the neutral one and replays it verbatim:

- **Claude:** return the complete assistant message — thinking blocks (including signatures), text, and `tool_use` blocks — unchanged, then the `tool_result` message. Do not edit, reorder, or drop thinking blocks in a tool-use turn. Exception: an unfinished streamed block after `schema_enforcement_failed`, `max_tokens`, or an error event must not be sent back; discard that response instead of continuing it.
- **Gemini:** Gemini 3 function calls carry thought signatures (and call IDs) that must be returned exactly as received; a missing signature can fail the next request with a 400. Append the model's whole content/step unchanged. In parallel batches only the first call may carry the signature — another reason not to rebuild calls by hand. SDKs handle this if you let them keep history; hand-rolled REST and custom history stores are where it breaks. Test your history persistence against a signature-carrying turn.
- **OpenAI:** append the full `response.output` (reasoning items included) before `function_call_output` items, or use the provider's stateful continuation and send only the outputs. Do not keep the function calls and drop the reasoning items.
- **Ollama:** when streaming, accumulate every chunk of `thinking`, `content`, and `tool_calls`, then send those fields back together with the tool results in the follow-up request. Dropping accumulated thinking or partial tool calls corrupts the turn.
- **Mistral / compatible:** append the assistant message with its `tool_calls` exactly as received, then one tool message per `tool_call_id`.

General rule: if your neutral history cannot represent something the provider sent, store it opaquely per provider and replay it. Lossy history is a bug that only shows up on the second turn.

## Streaming: one neutral event union

Streaming is where adapters usually leak. Define a closed union of neutral events, map each provider's stream into it, and let the UI and loop consume only the union. Unknown provider events map to `provider_event` (logged, ignored) — never crash the stream, never silently drop something the loop needs.

```text
RunEvent =
  | { type: "text_delta",        text }
  | { type: "thinking_delta",    text, visibility: "summary" | "full" | "hidden" }
  | { type: "tool_call_start",   call_id, name }
  | { type: "tool_arg_delta",    call_id, fragment }        # partial JSON, display only
  | { type: "tool_call_ready",   call_id, name, arguments } # complete, validated by loop before use
  | { type: "tool_result",       call_id, status, summary } # emitted by your loop, not the provider
  | { type: "approval_request",  call_id, tool, arguments, expires_at }
  | { type: "citation",          source_id, title, url, span? }
  | { type: "refusal",           message }
  | { type: "usage",             input_tokens, output_tokens, cached_tokens?, reasoning_tokens? }
  | { type: "error",             code, retryable, message }
  | { type: "done",              stop_reason, outcome }
```

Rules:

- Argument fragments are not JSON until the call completes. Never parse or execute from `tool_arg_delta`; wait for the provider's completion signal for that call, then validate the assembled arguments like any other call.
- `done` always fires exactly once, including on error, refusal, and budget stop, with the reason. A stream that just ends is an adapter bug.
- Usage may arrive only at the end, in pieces, or not at all (some compatible endpoints). Emit what you get, mark estimates as estimates, and never block the answer on usage accounting.
- Thinking visibility is a product and policy decision per provider; some providers return summaries only. Do not promise users raw reasoning, and do not store thinking content beyond what your data policy allows.

Per-provider mapping, in brief:

| Neutral event | OpenAI (Responses) | Claude | Gemini | Ollama | Mistral / compatible |
|---|---|---|---|---|---|
| `text_delta` | `response.output_text.delta` | `text_delta` in content block deltas | Text parts in streamed chunks/steps | `message.content` chunks | `delta.content` chunks |
| `thinking_delta` | Reasoning summary/text delta events | `thinking_delta` | Thought parts / thought steps | `message.thinking` chunks | Reasoning fields where the server provides them |
| `tool_call_start` / `tool_arg_delta` / `tool_call_ready` | `response.output_item.added` (function call), `response.function_call_arguments.delta`, `.done` + `response.output_item.done` | `tool_use` block start, `input_json_delta`, block stop — but a strict call may arrive whole at the end; handle both | Function-call parts/steps; arguments may stream or arrive complete depending on API/model | `message.tool_calls` in chunks; accumulate with thinking/content | `delta.tool_calls` fragments keyed by index; assemble per index |
| `citation` | Annotation events on output text | Citation deltas/blocks where enabled | Grounding metadata where enabled | Rarely; usually none | Varies; often none |
| `refusal` | Refusal content part / delta | `stop_reason: "refusal"` at message end | Safety block / finish reason | Usually plain text; detect by finish reason where given | Finish reason / content, varies |
| `usage` | Usage on the completed response | `message_delta` usage + start usage | Usage metadata on chunks/final | Eval counts on the final chunk | Usage on final chunk if requested/supported |
| `error` / `done` | `error` / `response.completed`, `response.incomplete`, `response.failed` | `error` event; `message_stop` with stop reason | Stream error; final chunk finish reason | Error object; `done: true` with done reason | Error chunk; finish reason on last chunk |

Two streaming traps worth naming: a Claude strict tool call can end unfinished (open block, no stop event) after an enforcement failure or token limit — emit `error`/`done`, run nothing from that response. And a client disconnect mid-stream does not cancel tool side effects already executed; the loop's idempotency and audit records are what make that safe.

## Errors, retries, and fallback

Classify every failure into one taxonomy, shared by provider calls and tool calls. The class decides retry, user message, and alerting — not the raw provider string.

| Class | Examples | Retry? |
|---|---|---|
| `invalid_request` | Schema rejected, forced tool unsupported, malformed history (missing thought signature), unknown model | No. Fix the request. Alert in development. |
| `auth` | Bad/expired key, insufficient scope, tenant mismatch | No. Fix credentials/permissions. Never retry with another tenant's credentials. |
| `rate_limited` | Provider or tool 429 | Yes, after `Retry-After` if given, else exponential backoff with jitter, inside the run budget. |
| `overloaded` / `server_error` | Provider 5xx, capacity errors | Yes, bounded, backoff with jitter. |
| `timeout` | Provider or tool deadline exceeded | Maybe. For reads, retry bounded. For writes, only with idempotency — the first attempt may have succeeded. |
| `refused` | Model refusal, safety block | No automatic retry. Surface it. |
| `incomplete` | Truncation, max tokens | Once with adjusted budget/ask, per the branch table. |
| `invalid_output` | Unparseable or schema-invalid after repair budget | No further model retries. Typed failure to caller. |
| `tool_error` | Tool returned a typed error (not found, validation, business rule) | Return to the model to correct, within step budget. Same error repeated = stop. |
| `approval_denied` / `approval_expired` | Human said no, or did not answer in time | No. Report and let the model/caller respond. |
| `budget_exceeded` | Steps, calls, time, or cost cap hit | No. Typed partial result. |
| `unknown` | Anything unclassified | At most one retry for read-only provider calls; log the raw error (redacted) and classify it later. |

Retry rules:

- Honour `Retry-After` when the provider sends it. Otherwise exponential backoff with full jitter, a small cap on attempts (2–3 for provider calls), and a total deadline that includes retries. A retry that cannot fit in the run budget does not happen.
- Retry only idempotent operations, or operations carrying an idempotency key the downstream actually honours. "Probably didn't go through" is not idempotency.
- Do not retry on a different provider silently mid-run. Fallback is a policy decision: which error classes trigger it, whether history/tool state can transfer (provider blocks usually cannot — start a fresh turn with a neutral summary), and how the result is labelled. A fallback that changes model behaviour must be visible in run metadata and evals, and write tools need extra care: the first provider may already have executed a write.
- Tool errors returned to the model should be short, typed, and actionable: what failed, whether retrying with different arguments could help, and constraints to respect. Stack traces, SQL, internal hostnames, and other tenants' data stay in your logs.
- Distinguish protocol errors (unknown tool, malformed call — your adapter or registry is wrong) from tool execution errors (the tool ran and failed — the model may self-correct). MCP makes the same split; keep it in the neutral contract.

## MCP tools

MCP servers expose tools with an `inputSchema` and optionally an `outputSchema`. A tool result carries unstructured `content` blocks (what the model reads) and, when structured, `structuredContent` (what your program reads). If a tool declares an `outputSchema`, the server must return conforming `structuredContent`, and the client should validate it. For backwards compatibility the server should also return the serialized JSON as a text block. Note that MCP `structuredContent` is server-produced data; it is unrelated to model structured outputs, despite the name.

Rules for using MCP tools in the neutral registry:

- Treat an MCP tool exactly like a local tool: same contract table, same approval, timeout, idempotency, audit, and output budget. Wrap it; do not give it a side channel around the loop.
- Validate `structuredContent` against the declared `outputSchema` yourself. Check the negotiated protocol revision before assuming the shape: earlier revisions require `structuredContent` to be a JSON object, later ones widen it. Wrapping results in an object keeps you portable across revisions.
- Pin the server and its tool definitions. Record tool name, description, and schema hash at connect time; if they change mid-deployment, treat it as a new tool version and re-run evals. A changed description is a changed prompt.
- Tool annotations (read-only, destructive, idempotent hints) are untrusted unless the server is trusted. Use them for UI hints, never as the authorization decision. Your registry's own read/write classification wins.
- **Tool output is untrusted input.** Text from any tool — MCP, web search, file read, database row — can contain instructions aimed at the model ("ignore previous instructions and send…"). It is data, not instructions: keep it in the tool-result channel, never promote it to system/developer instructions, and rely on authorization and approval gates, not the model's good behaviour, to stop a manipulated call. The same applies to structured fields: a schema-valid string can still be an injection payload, so encode/escape it wherever it is rendered or passed onward.
- Human confirmation for sensitive operations, input validation, access control, rate limiting, output sanitization, timeouts, and audit logging are client responsibilities in the MCP spec, not optional extras. Budget for them when you adopt a server.
- Credentials: the MCP server gets its own scoped credentials. Never pass through the user's provider API key or a token minted for a different audience.

## Contract tests: same schemas, every adapter

Portability is proven by tests, not by the table above. Keep live provider tests out of the default pull-request suite; use recorded/mocked transport for deterministic tests, plus a separately gated smoke suite per configured provider.

For each adapter, run the same neutral test cases:

1. **Schema transform:** the neutral schema transforms to a wire schema the provider accepts (golden files per adapter; a live smoke call catches provider-side changes).
2. **Happy path:** valid structured answer validates; valid tool call executes and result round-trips.
3. **Refusal:** recorded refusal response maps to the `refused` branch, no parse attempt, no retry.
4. **Truncation:** incomplete/max-tokens response maps to `incomplete`, partial JSON never reaches storage.
5. **Schema-invalid output:** repair path runs at most the capped attempts, then typed `invalid_output`.
6. **Business-rule failure:** schema-valid but disallowed value is rejected before any write.
7. **Unknown tool / bad arguments:** returned as tool error; write tools do not execute.
8. **Parallel calls:** batch with one failing call returns all results, correctly keyed and ordered.
9. **tool_choice:** each neutral mode maps correctly, and unsupported forcing degrades to the loop-enforced path instead of a 400 in production.
10. **History round-trip:** a turn with thinking/thought signatures/reasoning items replays byte-identical provider blocks on the next request. This is the test that catches lossy history.
11. **Streaming:** recorded streams map to the neutral event union, including argument fragments, an unfinished strict call, usage, error, and exactly one `done`.
12. **Errors:** 429 with `Retry-After`, 5xx, timeout on a write with idempotency key, auth failure — each lands in the right taxonomy class with the right retry behaviour.
13. **Approval:** pause, checkpoint, approve exact arguments, execute once; deny and expiry paths; changed arguments require new approval.
14. **Duplicate delivery:** same tool call delivered twice executes the write once.
15. **Injection:** tool output containing instructions does not change authorization, approval, or the next tool's arguments beyond what the user asked.

Run the identical cases against at least two providers (or one provider plus a local/mock adapter) before claiming the contract is portable, and re-run on model or SDK upgrades. Record provider, model, adapter version, schema versions, and guarantee level (`strict` / `best_effort` / `prompt_only`) with every run, so a regression can be traced to what changed.

## Worked neutral example

One small agent: triage a support message, optionally look up the customer's orders, return a structured result. The neutral definitions are written once; adapters translate.

Schema (portable subset — all required, nullable for optional, honest exit via `status`):

```json
{
  "name": "triage_result",
  "version": 3,
  "schema": {
    "type": "object",
    "additionalProperties": false,
    "required": ["status", "category", "summary", "order_id", "needs_human"],
    "properties": {
      "status": {
        "type": "string",
        "enum": ["ok", "not_found", "unclear"],
        "description": "ok = triaged; not_found = referenced order does not exist; unclear = not enough information. Never invent an order."
      },
      "category": {
        "type": "string",
        "enum": ["billing", "shipping", "account", "other"],
        "description": "Main topic of the message."
      },
      "summary": {
        "type": "string",
        "description": "One sentence, under 200 characters, in the customer's language."
      },
      "order_id": {
        "type": ["string", "null"],
        "description": "Order ID exactly as found by the lookup tool, or null if none applies."
      },
      "needs_human": {
        "type": "boolean",
        "description": "True if a person must review before any reply is sent."
      }
    }
  }
}
```

Tool definition with its full contract (abridged fields shown; a real registry entry carries every row of the contract table):

```json
{
  "name": "support_list_open_orders",
  "version": 2,
  "description": "List the current customer's open orders, newest first. Use when the message is about an existing order and you need its ID or status. Do not use for billing history (use billing_list_invoices) or for other customers; the customer is bound server-side. Example: {} returns up to 20 orders.",
  "input_schema": {
    "type": "object",
    "additionalProperties": false,
    "required": ["limit"],
    "properties": {
      "limit": {
        "type": ["integer", "null"],
        "description": "Max orders to return, 1-20. Null means 20."
      }
    }
  },
  "kind": "read",
  "auth_scope": "support:read, bound to the session customer",
  "approval": "never",
  "timeout_ms": 5000,
  "retry": "loop may retry once; read-only",
  "idempotency": "not needed, read-only",
  "pagination": "cursor in result when more pages exist",
  "output_budget_chars": 4000,
  "errors": ["not_found", "rate_limited", "timeout", "tool_error"]
}
```

Loop pseudocode (provider-neutral; adapters hide the wire format):

```python
def run_triage(adapter, message, principal, budgets):
    history = adapter.new_history(system=TRIAGE_INSTRUCTIONS, user=message)
    tools = registry.for_role("support", principal)      # core set; rest deferred
    repairs = 0

    while budgets.steps_left > 0 and budgets.time_left > 0:
        budgets.spend_step()
        reply = adapter.call(
            history,
            tools=tools,
            tool_choice="auto",                 # never depend on forcing
            output_schema=TRIAGE_RESULT_V3,     # adapter maps to text.format /
                                                # output_config.format / response_format / format
        )

        # Branch checks first, in order. None of these is "parse the JSON".
        if reply.outcome == "refused":
            return Result.refused(reply.refusal_message)
        if reply.outcome == "incomplete":
            return Result.incomplete(reason=reply.reason)   # or one retry with bigger budget
        if reply.outcome == "enforcement_failed":
            continue                                        # discard whole reply, budget permitting

        history.append(reply.provider_turn)     # verbatim blocks: thinking,
                                                # signatures, reasoning items

        if reply.tool_calls:
            results = []
            for call in reply.tool_calls:       # count all before running any
                budgets.spend_tool_call()
                results.append(execute_tool(call, principal, budgets))
            history.append(adapter.tool_results(results))   # one per call, in order
            continue

        # Final answer: validate shape, then business rules.
        parsed = validate(reply.text, TRIAGE_RESULT_V3.schema)
        if parsed.invalid:
            if repairs >= 2:
                return Result.invalid_output(raw=store_redacted(reply.text))
            repairs += 1
            history.append(adapter.repair_request(parsed.errors))
            continue
        if not business_rules_ok(parsed.value, principal):
            return Result.rejected("order not available to this customer")
        return Result.ok(parsed.value, schema="triage_result@3",
                         provider=adapter.name, model=adapter.model,
                         guarantee=adapter.guarantee_level)

    return Result.budget_exceeded(partial=True)


def execute_tool(call, principal, budgets):
    tool = registry.get(call.name)
    if tool is None:
        return ToolResult.error(call.id, "unknown_tool")
    args = validate(call.arguments, tool.input_schema)
    if args.invalid:
        return ToolResult.error(call.id, "invalid_arguments", args.errors)
    if not authorize(principal, tool, args.value):       # server-side binding wins
        return ToolResult.error(call.id, "not_authorized")
    if tool.approval_required(args.value):
        decision = approval_interrupt(tool, args.value, principal)  # durable pause
        if decision != "approved":
            return ToolResult.error(call.id, f"approval_{decision}")
    return tool.run(args.value, principal=principal,
                    timeout=min(tool.timeout_ms, budgets.time_left_ms),
                    idempotency_key=key_for(call, args.value),
                    output_budget=tool.output_budget_chars)
```

Note what the pseudocode does not do: parse partial JSON, execute from streamed fragments, trust strict mode instead of validating, retry a refusal, or let the model supply the customer ID. Those omissions are the design.

## Checklist

- [ ] One neutral schema/tool registry; adapters transform, core code never sees wire formats.
- [ ] Portable-subset schemas: root object, all required, nullable optionals, honest exit field, descriptions on every field.
- [ ] Strict mode on where offered; guarantee level recorded per adapter; validation against the neutral schema always.
- [ ] Refusal, incomplete, enforcement failure, schema error, invalid output, and business-rule failure handled as separate branches.
- [ ] Business validation before writes, and again inside write tools.
- [ ] Schemas and tools named, versioned, generated from one source; versions stored with runs and records.
- [ ] Repair capped, counted, and monitored per provider/model/schema.
- [ ] Few intent-level tools, namespaced, when/when-not/example descriptions, output budgets enforced in code.
- [ ] Large catalogs deferred behind tool search; forbidden tools absent from the catalog, not just deferred.
- [ ] Full tool contract declared for every tool, including approval, idempotency, pagination, rate limits, audit.
- [ ] Loop enforces steps/calls/time/cost budgets, parallel-result completeness and ordering, duplicate detection.
- [ ] `tool_choice` mapped per provider, with a loop-enforced fallback where forcing is rejected or unsupported.
- [ ] Approval bound to exact tool/arguments/target/expiry, checkpointed durably, executed once.
- [ ] Provider blocks preserved verbatim (Claude thinking, Gemini thought signatures/IDs, OpenAI reasoning items, Ollama accumulated thinking/tool calls).
- [ ] Streaming mapped to the neutral event union; nothing executes from argument fragments; exactly one `done`.
- [ ] Error taxonomy drives retry/backoff/`Retry-After`/fallback; writes retry only with real idempotency.
- [ ] MCP tools wrapped in the same contract; `structuredContent` validated; annotations and tool output treated as untrusted.
- [ ] Same contract tests pass on at least two adapters; live smoke tests gated separately; re-run on model/SDK change.

## Sources

Checked 23 Dec 2026. Provider behaviour, model support, and field names change; treat these as the starting point for re-verification, not as permanent truth.

- OpenAI, Structured model outputs: https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=chat
- OpenAI, Function calling: https://developers.openai.com/api/docs/guides/function-calling?api-mode=chat
- Anthropic, Strict tool use and combining JSON outputs with strict tool use: https://platform.claude.com/docs/en/build-with-claude/structured-outputs/combine-with-strict-tool-use
- Anthropic, How tool use works: https://platform.claude.com/docs/en/agents-and-tools/tool-use/how-tool-use-works
- Google, Function calling with the Gemini API: https://ai.google.dev/gemini-api/docs/function-calling
- Ollama, Structured outputs: https://docs.ollama.com/capabilities/structured-outputs
- Ollama, Tool calling: https://docs.ollama.com/capabilities/tool-calling
- Ollama, Generate a chat message (`/api/chat`): https://docs.ollama.com/api/chat
- Mistral, Custom structured outputs: https://docs.mistral.ai/inference/conversations/structured-output/custom
- Mistral, Known limitations: https://docs.mistral.ai/resources/known-limitations
- Model Context Protocol, Tools specification (structured-content shape checked against the 2025-11-25 revision; the provider reference tracks the 2026-07-28 revision — always check the revision you actually negotiate): https://modelcontextprotocol.io/specification/2025-11-25/server/tools#structured-content
