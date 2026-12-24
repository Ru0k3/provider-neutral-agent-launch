"""Skill packaging validation: frontmatter, sections, references.

These tests parse the skill instead of substring-matching it, so a renamed
section or a broken reference link fails here rather than in a user's
install.
"""

import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CANONICAL = ROOT / "provider-neutral-agent-launch"
REFERENCE_NAMES = sorted(p.name for p in (CANONICAL / "references").glob("*.md"))


def parse_frontmatter(text):
    assert text.startswith("---\n"), "SKILL.md must start with YAML frontmatter"
    _, frontmatter, body = text.split("---", 2)
    data = yaml.safe_load(frontmatter)
    assert isinstance(data, dict), "frontmatter must be a YAML mapping"
    return data, body


@pytest.fixture(scope="module")
def skill():
    text = (CANONICAL / "SKILL.md").read_text(encoding="utf-8")
    data, body = parse_frontmatter(text)
    return data, body


def test_skill_frontmatter_is_valid(skill):
    data, _ = skill
    assert data["name"] == "provider-neutral-agent-launch"
    assert re.fullmatch(r"[a-z0-9-]+", data["name"])
    description = data["description"]
    assert isinstance(description, str) and len(description) >= 80
    # The description is the trigger surface: it must say when to use the
    # skill and when not to, in provider-neutral terms.
    lowered = description.lower()
    assert "use when" in lowered
    assert "do not use" in lowered or "not use" in lowered
    assert "replaceable" in lowered
    assert re.fullmatch(r"\d+\.\d+\.\d+", str(data["metadata"]["version"])), "version must be semver"


def test_skill_version_matches_package_and_changelog(skill):
    data, _ = skill
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version = "([^"]+)"', pyproject, re.MULTILINE)
    assert match, "pyproject.toml must declare a version"
    version = str(data["metadata"]["version"])
    assert match.group(1) == version
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"[{version}]" in changelog
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"Version {version}" in readme


def test_skill_body_has_title_and_sections(skill):
    _, body = skill
    assert re.search(r"^# .+", body, re.MULTILINE), "skill needs an H1 title"
    sections = re.findall(r"^## .+", body, re.MULTILINE)
    assert len(sections) >= 8, f"expected a structured workflow, found {sections}"
    # Core contract vocabulary the workflow is built around.
    for term in ("provider", "host", "approval", "eval"):
        assert term in body.lower(), f"skill body should cover {term!r}"


def test_skill_links_every_reference(skill):
    _, body = skill
    for name in REFERENCE_NAMES:
        assert f"references/{name}" in body, f"SKILL.md must route readers to references/{name}"


@pytest.mark.parametrize("name", REFERENCE_NAMES)
def test_each_reference_exists_and_is_substantive(name):
    path = CANONICAL / "references" / name
    assert path.is_file(), f"missing {path.relative_to(ROOT)}"
    text = path.read_text(encoding="utf-8")
    assert len(text) > 1000, f"{name} looks like a stub"
    assert re.search(r"^# .+", text, re.MULTILINE), f"{name} needs an H1 title"
    assert len(re.findall(r"^## .+", text, re.MULTILINE)) >= 3, f"{name} needs sections"


def test_no_stale_committed_test_output():
    # Generated run output goes stale and misleads; CI artifacts replace it.
    assert not (ROOT / "tests" / "test-output.txt").exists()
    assert not (ROOT / "tests" / "provider-contract-output.txt").exists()
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "test-output.txt" not in readme
    assert "provider-contract-output.txt" not in readme


def test_eval_cases_are_well_formed():
    cases_path = ROOT / "evals" / "cases.jsonl"
    lines = [line for line in cases_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) >= 10, "eval suite needs at least 10 cases"
    ids = set()
    categories = set()
    for line in lines:
        case = json.loads(line)
        for field in ("id", "category", "prompt", "expected_behaviors", "must_not"):
            assert field in case, f"eval case missing {field}: {line[:80]}"
        assert case["id"] not in ids, f"duplicate eval id {case['id']}"
        ids.add(case["id"])
        categories.add(case["category"])
        assert len(case["prompt"]) >= 20
        assert case["expected_behaviors"], "each case needs at least one expected behavior"
        assert case["must_not"], "each case needs at least one must-not"
    assert len(categories) >= 5, "eval cases should span several categories"
    assert (ROOT / "evals" / "rubric.md").is_file()
    assert (ROOT / "evals" / "README.md").is_file()


def test_health_endpoint(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_mock_agent_endpoint(client, conversation_id):
    response = client.post("/run", json={"input": "hello", "conversation_id": conversation_id})
    assert response.status_code == 200
    body = response.json()
    assert body["output"] == "Mock agent received: hello"
    assert body["conversation_id"] == conversation_id
