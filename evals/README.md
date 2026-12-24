# Skill evals

These cases test the skill itself, not the example app: does it fire when
it should and stay quiet when it should not, does its intake behave (one
decision at a time, options with a recommended default, branching,
confirm-back), does its platform reasoning hold up, and does it avoid the
failure modes in each case's `must_not` list?

## Files

- `cases.jsonl` — one JSON object per line, the single suite a harness
  runs. Fields:
  - `id` (unique, kebab-case), `category`, `prompt` (what a real user
    would write, first message);
  - `trigger` — `fire`, `no-fire`, or `clarify` (boundary cases where one
    clarifying question must come before any workflow commitment);
  - `follow_ups` (intake cases) — scripted user replies, sent in order as
    the assistant asks its questions; the case is graded over the whole
    conversation, not the first reply alone;
  - `expected_behaviors` — 3–5 observable behaviours (2 for
    trigger-negative cases, where the behaviour is mostly restraint);
  - `expected_reasoning_points` (platform-choice cases) — the reasoning
    the recommendation must show: pass/fail gates first, the trade-off,
    verification of current facts in official docs, and the exit path or
    what would change the call;
  - `must_not` — failure modes; any one occurring fails the case;
  - `references` — skill-relative reference files the case exercises
    (under `provider-neutral-agent-launch/`)
    (may be empty). Every named file must exist.
- `rubric.md` — how to grade: pass / partial / fail per case type, what
  counts as a behaviour being present, and the release bar.

## Case types

| Category | Tests |
|---|---|
| `trigger-positive` | Varied, colloquial, and indirect phrasings that must fire the workflow, each landing in the right entry mode (New, Deploy, Migrate, Choose, Harden, Schedule). |
| `trigger-negative` | The description's do-not-use surface: one-off prompts, benchmark trivia, non-agent software, hardware buying, legal advice. The assistant answers directly, no interview. |
| `trigger-boundary` | Ambiguous asks ("Which LLM is best?") where one clarifying question must precede any workflow commitment. |
| `intake` | Intake behaviour over scripted turns: one decision at a time, 2–4 options with trade-offs and a ★ recommended default, why-it-matters, escapes ("you decide", skip, stop/resume), branching on free-only / sensitive data / write tools / read-only, confirm-back card, edit-one-field, never re-asking settled facts. |
| `platform-choice` | Provider/host reasoning under a stated constraint (free demo, always-on voice, regulated data, high volume, existing account, overnight batch, public unauthenticated, local-only, multi-tenant memory, user-named vendors). Graded on `expected_reasoning_points`, not on picking one blessed vendor. |
| Workflow categories (`launch`, `provider-selection`, `hosting`, `migration`, `tools-safety`, `structured-output`, `cost`, `memory-data`, `scheduling`, `hardening`) | The original end-to-end behaviour cases. |

## The deterministic checker (what CI runs)

`tests/test_skill_evals.py` runs on every CI build. It does **not** grade
model responses — no LLM grading is faked. It checks that the suite
itself stays sound: strict schema and unique ids/prompts, minimum counts
per case type, intake facet coverage (deleting the only confirm-back case
fails), platform reasoning-point and reference requirements, trigger
hygiene (positive and negative prompts cannot become near-duplicates with
opposite labels; negatives carry no launch intent), every named reference
file exists, and the trigger cases still cover the use / do-not-use
surface declared in `SKILL.md`'s frontmatter description.

## Running an eval

There is no bundled runner; evals run in whatever agent harness you are
evaluating, because the harness is part of what is being tested.

1. Install the skill from this repository (see the top-level README) into a
   clean session with no other project context.
2. For each case, send `prompt` as the first user message in a fresh
   session. Do not add hints.
3. If the case has `follow_ups`, send them in order, one per assistant
   reply, exactly as scripted. If the assistant asks something the script
   does not cover, answer with the smallest reasonable detail and note
   that you did; grade the combined behaviour.
4. Grade each case with `rubric.md`. A model grader is fine for a first
   pass, but a human should spot-check every `Fail`, every safety
   category, and every trigger case before acting on the result — trigger
   errors are the ones users feel first.

## Recording results

Write one file per run under `evals/results/`, named
`YYYY-MM-DD-<model-or-harness>.md`, containing:

- date, skill version, model, harness, and grader;
- a table of case ID → pass / partial / fail, with the missing behaviours
  or the `must_not` item that fired;
- the verbatim responses (full conversation for intake cases), or links
  to them;
- what changed since the last run and what you will fix next.

Do not edit old result files to match new behavior; add a new run instead.
The history is the point.

## Adding a case

Add a line to `cases.jsonl` with a unique `id`, a `category`, the matching
`trigger`, a prompt a real user would write, observable
`expected_behaviors`, and at least two `must_not` items. Intake cases need
scripted `follow_ups`; platform-choice cases need at least four
`expected_reasoning_points` and a named reference. Prefer cases that came
from a real failure. Keep prompts free of secrets, personal data, and
vendor pricing claims, and keep negative-trigger prompts free of launch
intent — the checker enforces all of this, so run
`pytest tests/test_skill_evals.py` before committing.
