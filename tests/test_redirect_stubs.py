"""Old root paths stay as small redirect stubs, never duplicate content."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANONICAL = ROOT / "provider-neutral-agent-launch"


def test_root_skill_stub_points_to_canonical() -> None:
    stub = (ROOT / "SKILL.md").read_text()
    assert "provider-neutral-agent-launch/SKILL.md" in stub
    assert len(stub.splitlines()) < 10


def test_reference_stubs_point_to_canonical() -> None:
    for canonical in sorted((CANONICAL / "references").glob("*.md")):
        stub_path = ROOT / "references" / canonical.name
        assert stub_path.exists(), f"missing redirect stub for {canonical.name}"
        stub = stub_path.read_text()
        assert f"../provider-neutral-agent-launch/references/{canonical.name}" in stub
        assert len(stub.splitlines()) < 10


def test_templates_stub_points_to_canonical() -> None:
    stub = (ROOT / "templates" / "README.md").read_text()
    assert "../provider-neutral-agent-launch/templates/README.md" in stub
    assert len(stub.splitlines()) < 10
