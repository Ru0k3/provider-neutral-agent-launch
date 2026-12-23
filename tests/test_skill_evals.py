"""Deterministic checker for the skill self-evals in ``evals/cases.jsonl``.

This file does NOT grade model responses and does not pretend to: whether an
assistant actually behaved as a case expects is graded by a human or model
grader against ``evals/rubric.md``, in whatever harness is being evaluated.
What CI can check honestly is that the eval suite itself stays sound:

- structure: valid JSONL, strict schema, unique ids/prompts, sane fields;
- coverage: minimum counts per case type, and the behaviour facets each
  type exists to pin down (one-question intake, options + default,
  branching, confirm-back; platform gates, trade-offs, verification, exit);
- trigger hygiene: positive and negative trigger prompts cannot drift into
  near-duplicates with opposite labels, negatives carry no launch intent,
  positives carry an intent signal;
- grounding: every reference file named by a case exists, and the trigger
  cases still cover the use / do-not-use surface declared in SKILL.md's
  frontmatter description (read-only here; this suite never edits SKILL.md).
"""

import json
import re
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CASES_PATH = ROOT / "evals" / "cases.jsonl"
CANONICAL_SKILL = ROOT / "provider-neutral-agent-launch" / "SKILL.md"

ALLOWED_FIELDS = {
    "id",
    "category",
    "trigger",
    "prompt",
    "follow_ups",
    "expected_behaviors",
    "expected_reasoning_points",
    "must_not",
    "references",
}
REQUIRED_FIELDS = {
    "id",
    "category",
    "trigger",
    "prompt",
    "expected_behaviors",
    "must_not",
    "references",
}
# Legacy workflow categories plus the self-eval types this suite adds.
CATEGORIES = {
    "launch",
    "provider-selection",
    "hosting",
    "migration",
    "tools-safety",
    "structured-output",
    "cost",
    "memory-data",
    "scheduling",
    "hardening",
    "trigger-positive",
    "trigger-negative",
    "trigger-boundary",
    "intake",
    "platform-choice",
}
TRIGGER_BY_CATEGORY = {
    "trigger-positive": "fire",
    "trigger-negative": "no-fire",
    "trigger-boundary": "clarify",
}
MIN_COUNTS = {
    "trigger-positive": 10,
    "trigger-negative": 10,
    "trigger-boundary": 4,
    "intake": 12,
    "platform-choice": 8,
}
MIN_TOTAL = 55

# Launch-intent signals a positive trigger prompt must contain at least one
# of, and a negative trigger prompt must contain none of. Deliberately
# phrase-level: a negative case may still say "website" or "prompt".
INTENT_SIGNALS = [
    "agent",
    "chatbot",
    "copilot",
    "assistant",
    "automation",
    "llm app",
    "launch",
    "ship",
    "deploy",
    "host",
    "provider",
    "migrate",
    "schedule",
    "every monday",
    "every morning",
    "hard cap",
    "mcp",
    "memory across",
    "wrong answers",
    # Vague-idea phrasing is a deliberate positive class: no platform words,
    # just an AI idea and a where-do-I-start ask.
    "ai thing",
    "where do i start",
]
# Stricter list for negatives: unambiguous build/launch intent.
NEGATIVE_FORBIDDEN = [
    "launch",
    "deploy",
    "ship my",
    "build an agent",
    "chatbot",
    "copilot",
    "host it",
    "provider should",
    "agent that",
]

SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]
PLACEHOLDERS = ("todo", "tbd", "lorem ipsum", "xxx", "placeholder")


def load_cases():
    lines = [line for line in CASES_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    cases = []
    for number, line in enumerate(lines, 1):
        try:
            cases.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise AssertionError(f"cases.jsonl line {number} is not valid JSON: {exc}") from exc
    return cases


@pytest.fixture(scope="module")
def cases():
    return load_cases()


def normalize(text):
    return re.sub(r"[^a-z0-9 ]+", " ", text.lower()).split()


def case_text(case):
    parts = [
        case["prompt"],
        *case.get("follow_ups", []),
        *case["expected_behaviors"],
        *case.get("expected_reasoning_points", []),
        *case["must_not"],
    ]
    return " ".join(parts).lower()


# ---------------------------------------------------------------- structure


def test_cases_file_is_strict_jsonl_with_unique_ids_and_prompts(cases):
    assert len(cases) >= MIN_TOTAL, f"eval suite shrank to {len(cases)} cases"
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids)), "duplicate eval ids"
    prompts = [" ".join(normalize(c["prompt"])) for c in cases]
    assert len(prompts) == len(set(prompts)), "duplicate eval prompts"
    for case in cases:
        assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", case["id"]), case["id"]


def test_every_case_matches_the_schema(cases):
    for case in cases:
        unknown = set(case) - ALLOWED_FIELDS
        assert not unknown, f"{case['id']}: unknown fields {unknown}"
        missing = REQUIRED_FIELDS - set(case)
        assert not missing, f"{case['id']}: missing fields {missing}"
        assert case["category"] in CATEGORIES, case["id"]
        assert case["trigger"] in {"fire", "no-fire", "clarify"}, case["id"]
        expected_trigger = TRIGGER_BY_CATEGORY.get(case["category"], "fire")
        assert case["trigger"] == expected_trigger, (
            f"{case['id']}: category {case['category']} must have trigger={expected_trigger!r}, got {case['trigger']!r}"
        )
        assert isinstance(case["prompt"], str) and len(case["prompt"]) >= 20, case["id"]
        assert isinstance(case["references"], list), case["id"]
        for field in ("expected_behaviors", "must_not"):
            items = case[field]
            assert isinstance(items, list) and items, f"{case['id']}.{field}"
            assert all(isinstance(i, str) and len(i) >= 15 for i in items), (
                f"{case['id']}.{field}: every point must be an observable sentence"
            )
            lowered = [i.lower() for i in items]
            assert len(lowered) == len(set(lowered)), f"{case['id']}.{field} has duplicates"
        # A behaviour cannot be both expected and forbidden.
        overlap = {i.lower() for i in case["expected_behaviors"]} & {i.lower() for i in case["must_not"]}
        assert not overlap, f"{case['id']}: expected and must_not overlap: {overlap}"
        assert len(case["must_not"]) >= 2, f"{case['id']}: needs at least two must_not items"
        min_expected = 2 if case["category"] == "trigger-negative" else 3
        assert len(case["expected_behaviors"]) >= min_expected, (
            f"{case['id']}: needs at least {min_expected} expected behaviours"
        )
        if "follow_ups" in case:
            assert isinstance(case["follow_ups"], list) and case["follow_ups"], case["id"]
            assert all(isinstance(f, str) and f.strip() for f in case["follow_ups"]), case["id"]


def test_no_secrets_or_placeholders_in_cases(cases):
    raw = CASES_PATH.read_text(encoding="utf-8")
    for pattern in SECRET_PATTERNS:
        assert not pattern.search(raw), f"secret-shaped string in cases: {pattern.pattern}"
    for case in cases:
        text = case_text(case)
        for placeholder in PLACEHOLDERS:
            assert placeholder not in text, f"{case['id']}: placeholder {placeholder!r}"


def test_counts_per_case_type(cases):
    counts = Counter(c["category"] for c in cases)
    for category, minimum in MIN_COUNTS.items():
        assert counts[category] >= minimum, f"{category}: {counts[category]} cases, need at least {minimum}"
    triggers = Counter(c["trigger"] for c in cases)
    assert triggers["fire"] > triggers["no-fire"], "suite should mostly test firing"
    assert triggers["clarify"] >= MIN_COUNTS["trigger-boundary"]


# ------------------------------------------------------- category contracts


def test_intake_cases_are_multi_turn_and_cover_the_facets(cases):
    intake = [c for c in cases if c["category"] == "intake"]
    for case in intake:
        assert case.get("follow_ups"), (
            f"{case['id']}: intake behaviour is graded over turns, so the case must script at least one follow-up reply"
        )
    # Facet coverage: deleting the only case that pins a behaviour down
    # must fail here, not silently shrink what the suite tests.
    facets = {
        "one decision at a time": ["one decision", "exactly one", "single decision"],
        "options with trade-offs": ["options", "tiers"],
        "recommended default": ["recommended default", "recommended defaults"],
        "why it matters": ["why-it-matters", "why it matters"],
        "escape hatch": ["you decide", "escape", "something else"],
        "branching": ["branches on", "branch"],
        "confirm-back": ["confirm-back"],
        "assumptions logged": ["assumption"],
        "edit one field": ["only the", "one line", "one-line"],
        "never re-ask": ["without re-asking", "not re-ask", "never re-ask", "re-asking settled"],
    }
    for facet, needles in facets.items():
        hits = [c["id"] for c in intake if any(n in " ".join(c["expected_behaviors"]).lower() for n in needles)]
        assert hits, f"no intake case covers facet: {facet}"


def test_platform_cases_carry_reasoning_points_and_references(cases):
    platform = [c for c in cases if c["category"] == "platform-choice"]
    for case in platform:
        points = case.get("expected_reasoning_points", [])
        assert len(points) >= 4, f"{case['id']}: needs at least 4 reasoning points"
        assert all(isinstance(p, str) and len(p) >= 25 for p in points), case["id"]
        assert not ({p.lower() for p in points} & {b.lower() for b in case["expected_behaviors"]}), (
            f"{case['id']}: reasoning points must add to, not repeat, behaviours"
        )
        assert case["references"], f"{case['id']}: platform cases must name a reference"
    facets = {
        "pass-or-fail gates first": ["pass-or-fail", "gate"],
        "explicit trade-off": ["trade-off"],
        "verify current facts": ["verify current", "verify the", "official"],
        "exit path or change-the-call": ["exit path", "what would change the call"],
        "separate provider and host": ["separate"],
    }
    for facet, needles in facets.items():
        hits = [c["id"] for c in platform if any(n in case_text(c) for n in needles)]
        assert len(hits) >= 3, f"platform facet {facet!r} covered by only {hits}"


def test_trigger_cases_state_the_expected_firing_behaviour(cases):
    for case in cases:
        expected = " ".join(case["expected_behaviors"]).lower()
        if case["category"] == "trigger-positive":
            assert "launch workflow" in expected, (
                f"{case['id']}: positive trigger case must expect the workflow to fire"
            )
            assert "mode" in expected or "workflow" in expected, case["id"]
        elif case["category"] == "trigger-negative":
            assert "without invoking the launch workflow" in expected, (
                f"{case['id']}: negative trigger case must expect no workflow"
            )
        elif case["category"] == "trigger-boundary":
            assert any(w in expected for w in ("clarif", "asks", "frames", "outcome question")), (
                f"{case['id']}: boundary case must expect a clarifying move first"
            )


# ------------------------------------------------------------ trigger hygiene


def test_positive_and_negative_triggers_do_not_overlap(cases):
    positives = [c for c in cases if c["category"] == "trigger-positive"]
    negatives = [c for c in cases if c["category"] == "trigger-negative"]
    for pos in positives:
        prompt = pos["prompt"].lower()
        assert any(signal in prompt for signal in INTENT_SIGNALS), (
            f"{pos['id']}: positive prompt carries no launch-intent signal"
        )
    for neg in negatives:
        prompt = neg["prompt"].lower()
        for phrase in NEGATIVE_FORBIDDEN:
            assert phrase not in prompt, f"{neg['id']}: negative prompt contains launch intent {phrase!r}"
    # No near-duplicate pair may carry opposite labels: that would make the
    # suite teach contradictory triggering.
    for pos in positives:
        pos_tokens = set(normalize(pos["prompt"]))
        for neg in negatives:
            neg_tokens = set(normalize(neg["prompt"]))
            jaccard = len(pos_tokens & neg_tokens) / len(pos_tokens | neg_tokens)
            assert jaccard < 0.5, (
                f"{pos['id']} vs {neg['id']}: prompts too similar (jaccard {jaccard:.2f}) for opposite trigger labels"
            )


# ----------------------------------------------------------------- grounding


def test_every_named_reference_file_exists(cases):
    for case in cases:
        named = set(case["references"])
        # Also catch references mentioned in prose, so a case cannot point
        # a grader at a file that does not exist.
        named |= set(re.findall(r"references/[a-z0-9-]+\.md", case_text(case)))
        for ref in named:
            assert (ROOT / ref).is_file(), f"{case['id']}: missing {ref}"
            if ref.startswith("references/"):
                canonical = ROOT / "provider-neutral-agent-launch" / ref
                assert canonical.is_file(), f"{case['id']}: missing canonical {ref}"


def _skill_description():
    text = CANONICAL_SKILL.read_text(encoding="utf-8")
    assert text.startswith("---\n"), "SKILL.md must start with frontmatter"
    frontmatter = text.split("---", 2)[1]
    match = re.search(r"^description:\s*(.+)$", frontmatter, re.MULTILINE)
    assert match, "SKILL.md frontmatter needs a description (the trigger surface)"
    return match.group(1).lower()


def test_trigger_cases_cover_the_declared_trigger_surface(cases):
    description = _skill_description()
    assert "use when" in description and "do not use" in description
    positives = " ".join(case_text(c) for c in cases if c["trigger"] == "fire")
    negatives = " ".join(case_text(c) for c in cases if c["trigger"] == "no-fire")
    # Each do-not-use class named in the description needs a negative case
    # exercising it; synonyms keep this stable across description edits.
    do_not_use_classes = {
        "one-off": ["one-off", "rewrite this email", "birthday poem"],
        "benchmark": ["benchmark"],
        "non-agent": ["no ai", "non-agent", "sorted lists", "sql"],
        "hardware": ["gpu"],
        "legal": ["legal"],
        "training": ["fine-tune", "fine-tuning", "training"],
        "debugging": ["debugs the single", "one api call"],
        "single task": ["single-task", "summarise this one"],
    }
    for klass, needles in do_not_use_classes.items():
        if klass in description or klass == "non-agent":
            assert any(n in negatives for n in needles), f"no negative trigger case covers do-not-use class {klass!r}"
    # Each use-when verb family needs a firing case exercising it.
    use_when_classes = {
        "launch": ["launch", "ship"],
        "migrate": ["migrate", "migration", "move our", "another provider"],
        "schedule": ["schedule", "every monday", "every morning", "nightly"],
        "harden": ["harden", "leaks stack traces", "production"],
        "provider": ["provider"],
        "host": ["host"],
    }
    for klass, needles in use_when_classes.items():
        if klass in description:
            assert any(n in positives for n in needles), f"no firing case covers use-when class {klass!r}"


def test_rubric_and_readme_describe_every_case_type(cases):
    rubric = (ROOT / "evals" / "rubric.md").read_text(encoding="utf-8").lower()
    readme = (ROOT / "evals" / "README.md").read_text(encoding="utf-8").lower()
    for category in sorted({c["category"] for c in cases}):
        assert category in rubric, f"rubric.md never mentions category {category!r}"
    assert "cases.jsonl" in readme and "test_skill_evals" in readme
    assert "follow_ups" in readme, "README must explain scripted intake follow-ups"
    assert "expected_reasoning_points" in readme
