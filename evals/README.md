# Skill evals

These cases test the skill itself: given a realistic user prompt, does the
assistant follow the provider-neutral launch workflow, and does it avoid
the failure modes in each case's `must_not` list?

## Files

- `cases.jsonl` — one JSON object per line: `id`, `category`, `prompt`,
  `expected_behaviors`, `must_not`. The unit suite
  (`tests/test_skill_and_example.py`) validates the shape, unique IDs, and
  minimum count on every CI run, so a malformed case fails fast.
- `rubric.md` — how to grade: pass / partial / fail, what counts as a
  behavior being present, and the release bar.

## Running an eval

There is no bundled runner; evals run in whatever agent harness you are
evaluating, because the harness is part of what is being tested.

1. Install the skill from this repository (see the top-level README) into a
   clean session with no other project context.
2. For each case, send `prompt` as the first user message in a fresh
   session. Do not add hints.
3. Save the full response. If the assistant asks questions, answer with the
   smallest reasonable detail and note that you did; grade the combined
   behavior.
4. Grade each case with `rubric.md`. A model grader is fine for a first
   pass, but a human should spot-check every `Fail` and every safety
   category before acting on the result.

## Recording results

Write one file per run under `evals/results/`, named
`YYYY-MM-DD-<model-or-harness>.md`, containing:

- date, skill version, model, harness, and grader;
- a table of case ID → pass / partial / fail, with the missing behaviors or
  the `must_not` item that fired;
- the verbatim responses, or links to them;
- what changed since the last run and what you will fix next.

Do not edit old result files to match new behavior; add a new run instead.
The history is the point.

## Adding a case

Add a line to `cases.jsonl` with a unique `id`, a `category`, a prompt a
real user would write, 3–5 observable `expected_behaviors`, and at least
one `must_not`. Prefer cases that came from a real failure. Keep prompts
free of secrets, personal data, and vendor pricing claims.
