"""Tests for scripts/validate_build_sheet.py (and its canonical copy).

The validator accepts the provider-adapters.md section 13 sheet, the
SKILL.md section 16 record, or a merge of both; a sheet must complete
every profile it starts.
"""

import copy
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "validate_build_sheet.py"
CANONICAL = ROOT / "provider-neutral-agent-launch" / "scripts" / "validate_build_sheet.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("validate_build_sheet", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


validator = _load_module()


def s13_sheet():
    """Section 13 shape, modelled on the filled example in the reference."""
    return {
        "verified_on": "2026-12-23",
        "agent": {
            "name": "support-agent",
            "version": "1.4.0",
            "artifact_hash": "sha256:EXAMPLE",
            "prompts_version": "prompts@2026-12-20",
            "skills": [],
        },
        "providers": [
            {
                "role": "primary",
                "provider": "openai",
                "platform": "first-party",
                "api_surface": "responses",
                "model_id": "model-x",
                "model_snapshot": None,
                "deprecation_date": None,
                "auth": {"type": "api_key", "secret_ref": "secret-manager://prod/openai"},
                "region": "us-east",
                "state_mode": "stateless_replay",
                "capabilities": {"function_tools": "verified", "streaming": "beta"},
                "retention": {"responses": "store=false"},
                "beta_headers": [],
                "pricing_verified_on": "2026-12-23",
                "sources": ["https://example.com/docs"],
            }
        ],
        "tools": [{"name": "orders.lookup", "version": "3", "side_effect_class": "read", "approval": "never"}],
        "protocols": {"mcp_revision": "2026-07-28"},
        "guardrails": {"input": "classifier (blocking)"},
        "data": {"residency": "us", "zdr": "approved", "trace_content_capture": "off"},
        "operations": {
            "budgets": {"max_turns": 12, "deadline_seconds": 120},
            "contract_tests": "ci fixtures + nightly live smoke",
            "evals": "capability+regression, same suite both providers",
        },
    }


def s16_sheet():
    """SKILL.md section 16 shape with every placeholder filled in."""
    return {
        "mode": "team",
        "outcome_contract": {"job": "draft replies", "done_when": ">=85% usable on 30 tickets"},
        "intake": {
            "decisions": ["audience: support team", {"decision": "budget", "choice": "$20/month hard cap"}],
            "confirm_back": "approved",
        },
        "assumptions": ["Memory: none — not asked, job is per-ticket."],
        "non_goals": ["auto-send"],
        "kill_criteria": ["pass rate below 70% after two fixes"],
        "provider": {
            "name": "openai",
            "model_snapshot": "model-x-2026-12",
            "fallback": "local model",
            "scorecard": {},
            "source": "https://example.com/pricing",
            "checked": "2026-12-23",
        },
        "runtime": "python 3.12",
        "host": {"name": "scale-to-zero paas", "source": "https://example.com/host-pricing", "checked": "2026-12-23"},
        "data": {"class": "customer emails"},
        "tools": ["orders.lookup"],
        "cost": {"per_run_p50": 0.02, "per_run_p95": 0.09, "monthly_ceiling": 20, "caps": {"per_day": 2}},
        "evals": {"capability": "30 tickets", "regression": "golden set", "pass_rate": 0.87},
        "portability": "untested",
        "security_exceptions": [],
        "release": {"id": "v1", "rollback": "flip PROVIDER flag", "kill_switch": "AGENT_ENABLED=false"},
        "owner": "krishna",
    }


def merged_sheet():
    sheet = s16_sheet()
    sheet.update(s13_sheet())  # tools/data take the stricter section 13 shape
    return sheet


def run_cli(*args, stdin=None):
    return subprocess.run([sys.executable, str(SCRIPT), *args], input=stdin, capture_output=True, text=True, timeout=30)


def write_sheet(tmp_path, sheet):
    path = tmp_path / "build-sheet.json"
    path.write_text(json.dumps(sheet), encoding="utf-8")
    return path


# ---------------------------------------------------------------- valid ---


@pytest.mark.parametrize("sheet", [s13_sheet(), s16_sheet(), merged_sheet()], ids=["section13", "section16", "merged"])
def test_valid_sheets_pass(sheet):
    assert validator.validate(sheet) == []


def test_valid_file_arg_exit_0(tmp_path):
    result = run_cli(str(write_sheet(tmp_path, merged_sheet())))
    assert result.returncode == 0
    assert "OK" in result.stdout


@pytest.mark.parametrize("args", [["-"], []])
def test_valid_stdin_exit_0(args):
    result = run_cli(*args, stdin=json.dumps(s13_sheet()))
    assert result.returncode == 0
    assert "<stdin>" in result.stdout


def test_help_exit_0():
    result = run_cli("--help")
    assert result.returncode == 0
    assert "build-sheet" in result.stdout
    assert "stdin" in result.stdout


def test_unknown_extra_fields_allowed():
    sheet = merged_sheet()
    sheet["future_section"] = {"anything": True}
    assert validator.validate(sheet) == []


def test_canonical_copy_byte_identical_and_runnable(tmp_path):
    assert CANONICAL.read_bytes() == SCRIPT.read_bytes()
    result = subprocess.run(
        [sys.executable, str(CANONICAL), str(write_sheet(tmp_path, s16_sheet()))],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0


# ------------------------------------------------------- missing sections ---

S13_REQUIRED = ["verified_on", "agent", "providers", "tools", "guardrails", "data", "operations"]
S16_REQUIRED = ["outcome_contract", "intake", "assumptions", "provider", "host", "cost", "evals", "owner"]


@pytest.mark.parametrize("section", S13_REQUIRED + S16_REQUIRED)
def test_each_missing_section_fails_and_is_named(section):
    sheet = merged_sheet()
    del sheet[section]
    errors = validator.validate(sheet)
    assert any(section in e and "missing" in e for e in errors), errors


@pytest.mark.parametrize("section", S13_REQUIRED)
def test_missing_section13_section_fails_via_cli(tmp_path, section):
    sheet = s13_sheet()
    del sheet[section]
    result = run_cli(str(write_sheet(tmp_path, sheet)))
    assert result.returncode == 1
    assert section in result.stderr


def test_empty_object_fails():
    errors = validator.validate({})
    assert errors and "no recognised" in errors[0]


@pytest.mark.parametrize("sheet", [[], "sheet", 42, None])
def test_non_object_top_level_fails(sheet):
    errors = validator.validate(sheet)
    assert errors and "must be a JSON object" in errors[0]


# --------------------------------------------------------- invalid fields ---


def mutated(sheet, path, value):
    sheet = copy.deepcopy(sheet)
    target = sheet
    for key in path[:-1]:
        target = target[key]
    if value is ...:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return sheet


INVALID_CASES = [
    # (base, path, bad value, expected fragment)
    (s13_sheet, ("verified_on",), "23-12-2026", "verified_on"),
    (s13_sheet, ("verified_on",), "2026-02-30", "not a real calendar date"),
    (s13_sheet, ("agent",), "support-agent", "agent: must be an object"),
    (s13_sheet, ("agent", "name"), "  ", "agent.name"),
    (s13_sheet, ("agent", "artifact_hash"), ..., "agent.artifact_hash"),
    (s13_sheet, ("providers",), [], "providers: must record at least one"),
    (s13_sheet, ("providers",), {}, "providers: must be an array"),
    (s13_sheet, ("providers", 0, "role"), "main", "providers[0].role"),
    (s13_sheet, ("providers", 0, "role"), "fallback", "primary"),
    (s13_sheet, ("providers", 0, "provider"), "", "providers[0].provider"),
    (s13_sheet, ("providers", 0, "model_id"), ..., "model_id"),
    (s13_sheet, ("providers", 0, "auth", "type"), "password", "auth.type"),
    (s13_sheet, ("providers", 0, "capabilities"), {"streaming": "yes"}, "capabilities.streaming"),
    (s13_sheet, ("providers", 0, "retention"), {"responses": 30}, "retention.responses"),
    (s13_sheet, ("providers", 0, "sources"), [], "sources"),
    (s13_sheet, ("providers", 0, "sources"), ["docs page"], "http(s) URL"),
    (s13_sheet, ("tools", 0, "side_effect_class"), "delete", "side_effect_class"),
    (s13_sheet, ("tools", 0, "approval"), "sometimes", "approval"),
    (s13_sheet, ("guardrails",), {"input": True}, "guardrails.input"),
    (s13_sheet, ("data", "zdr"), ..., "data.zdr"),
    (s13_sheet, ("data", "trace_content_capture"), "full", "trace_content_capture"),
    (s13_sheet, ("operations", "budgets"), {}, "operations.budgets"),
    (s13_sheet, ("operations", "budgets"), {"max_turns": "12"}, "operations.budgets.max_turns: must be a number"),
    (s13_sheet, ("operations", "budgets"), {"max_turns": True}, "must be a number"),
    (s13_sheet, ("operations", "budgets"), {"max_turns": 0}, "greater than 0"),
    (s13_sheet, ("operations", "contract_tests"), "", "contract_tests"),
    (s16_sheet, ("outcome_contract",), {}, "outcome_contract"),
    (s16_sheet, ("intake",), [], "intake: must be an object"),
    (s16_sheet, ("intake", "decisions"), "budget", "intake.decisions"),
    (s16_sheet, ("intake", "decisions"), [42], "intake.decisions[0]"),
    (s16_sheet, ("intake", "decisions"), [""], "intake.decisions[0]"),
    (s16_sheet, ("intake", "decisions"), [{"choice": "$20"}], "must name what was decided"),
    (s16_sheet, ("intake", "confirm_back"), "yes", "confirm_back"),
    (s16_sheet, ("intake", "confirm_back"), ..., "confirm_back"),
    (s16_sheet, ("assumptions",), "none", "assumptions: must be an array"),
    (s16_sheet, ("assumptions",), [42], "assumptions[0]"),
    (s16_sheet, ("assumptions",), [""], "assumptions[0]"),
    (s16_sheet, ("provider", "name"), "", "provider.name"),
    (s16_sheet, ("provider", "model_snapshot"), ..., "model_snapshot"),
    (s16_sheet, ("provider", "checked"), "last week", "provider.checked"),
    (s16_sheet, ("host", "name"), ..., "host.name"),
    (s16_sheet, ("host",), "paas", "host: must be an object"),
    (s16_sheet, ("cost", "per_run_p50"), "$0.02", "cost.per_run_p50"),
    (s16_sheet, ("cost", "per_run_p50"), True, "must be a number"),
    (s16_sheet, ("cost", "monthly_ceiling"), -5, "cost.monthly_ceiling"),
    (s16_sheet, ("cost", "per_run_p95"), 0.01, "below cost.per_run_p50"),
    (s16_sheet, ("cost", "caps"), {"per_day": "2"}, "cost.caps.per_day"),
    (s16_sheet, ("cost", "monthly_ceiling"), ..., "monthly_ceiling"),
    (s16_sheet, ("evals", "pass_rate"), "87%", "evals.pass_rate"),
    (s16_sheet, ("evals", "pass_rate"), 101, "at most 100"),
    (s16_sheet, ("portability",), "probably", "portability"),
    (s16_sheet, ("release", "kill_switch"), ..., "kill_switch"),
    (s16_sheet, ("owner",), "", "owner"),
]


@pytest.mark.parametrize(
    "base,path,value,fragment", INVALID_CASES, ids=[f"{'.'.join(map(str, c[1]))}={c[2]!r}" for c in INVALID_CASES]
)
def test_invalid_field_fails_with_message(base, path, value, fragment):
    errors = validator.validate(mutated(base(), path, value))
    assert any(fragment in e for e in errors), errors


def test_all_errors_reported_not_just_first(tmp_path):
    sheet = merged_sheet()
    sheet["owner"] = ""
    sheet["cost"]["monthly_ceiling"] = "20"
    del sheet["guardrails"]
    result = run_cli(str(write_sheet(tmp_path, sheet)))
    assert result.returncode == 1
    for fragment in ("owner", "monthly_ceiling", "guardrails"):
        assert fragment in result.stderr
    assert "INVALID (3 errors)" in result.stderr


def test_intake_decision_object_and_string_forms_pass():
    sheet = s16_sheet()
    sheet["intake"]["decisions"] = [
        "memory: none",
        {"question": "budget?", "answer": "$20/month"},
        {"topic": "host", "choice": "scale-to-zero"},
    ]
    assert validator.validate(sheet) == []


def test_zero_cost_and_empty_assumptions_pass():
    sheet = s16_sheet()
    sheet["assumptions"] = []
    sheet["cost"] = {"per_run_p50": 0, "per_run_p95": 0, "monthly_ceiling": 0, "caps": {}}
    assert validator.validate(sheet) == []


# ------------------------------------------------------------ input errors ---


def test_malformed_json_file_exit_2(tmp_path):
    path = tmp_path / "build-sheet.json"
    path.write_text("{not json", encoding="utf-8")
    result = run_cli(str(path))
    assert result.returncode == 2
    assert "not valid JSON" in result.stderr
    assert "line 1" in result.stderr


def test_malformed_json_stdin_exit_2():
    result = run_cli("-", stdin='{"verified_on": }')
    assert result.returncode == 2
    assert "not valid JSON" in result.stderr


def test_empty_stdin_exit_2():
    assert run_cli("-", stdin="").returncode == 2


def test_missing_file_exit_2(tmp_path):
    result = run_cli(str(tmp_path / "nope.json"))
    assert result.returncode == 2
    assert "cannot read" in result.stderr


def test_directory_as_path_exit_2(tmp_path):
    assert run_cli(str(tmp_path)).returncode == 2


def test_duplicate_keys_fail(tmp_path):
    path = tmp_path / "build-sheet.json"
    text = json.dumps(s16_sheet())
    path.write_text('{"owner": "a", ' + text[1:], encoding="utf-8")
    result = run_cli(str(path))
    assert result.returncode == 1
    assert "duplicate key 'owner'" in result.stderr


def test_nan_literal_is_malformed_exit_2():
    sheet = json.dumps(s16_sheet()).replace('"pass_rate": 0.87', '"pass_rate": NaN')
    result = run_cli("-", stdin=sheet)
    assert result.returncode == 2
    assert "NaN" in result.stderr


def test_top_level_array_via_cli_exit_1():
    result = run_cli("-", stdin="[]")
    assert result.returncode == 1
    assert "must be a JSON object" in result.stderr


# --- main() in-process: exit codes are the CLI contract (0/1/2) ---


def test_main_valid_file_returns_0(tmp_path, capsys):
    path = tmp_path / "build-sheet.json"
    path.write_text(json.dumps(s13_sheet()), encoding="utf-8")
    assert validator.main([str(path)]) == 0
    assert "valid build sheet" in capsys.readouterr().out


def test_main_invalid_sheet_returns_1(tmp_path, capsys):
    path = tmp_path / "build-sheet.json"
    path.write_text(json.dumps({"verified_on": "not-a-date"}), encoding="utf-8")
    assert validator.main([str(path)]) == 1
    assert "INVALID" in capsys.readouterr().err


def test_main_malformed_and_nan_return_2(tmp_path, capsys):
    path = tmp_path / "build-sheet.json"
    path.write_text("{not json", encoding="utf-8")
    assert validator.main([str(path)]) == 2
    path.write_text('{"pass_rate": NaN}', encoding="utf-8")
    assert validator.main([str(path)]) == 2
    assert "not valid JSON" in capsys.readouterr().err


def test_main_missing_file_returns_2(tmp_path, capsys):
    assert validator.main([str(tmp_path / "nope.json")]) == 2
    assert "cannot read" in capsys.readouterr().err


def test_main_reads_stdin(monkeypatch, capsys):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(s13_sheet())))
    assert validator.main([]) == 0
    assert "<stdin>" in capsys.readouterr().out


def test_main_duplicate_keys_are_invalid(tmp_path, capsys):
    path = tmp_path / "build-sheet.json"
    sheet = json.dumps(s13_sheet())
    path.write_text('{"owner": "a", "owner": "b", ' + sheet[1:], encoding="utf-8")
    assert validator.main([str(path)]) == 1
    assert "duplicate key" in capsys.readouterr().err
