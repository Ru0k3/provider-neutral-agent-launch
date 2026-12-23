#!/usr/bin/env python3
"""Validate a ``build-sheet.json`` before launch (stdlib only).

Two documented shapes exist and a real sheet may merge them:

* Provider evidence sheet -- ``references/provider-adapters.md`` section 13:
  ``verified_on``, ``agent``, ``providers``, ``tools``, ``guardrails``,
  ``data``, ``operations``.
* Launch record -- ``SKILL.md`` section 16: ``outcome_contract``, ``intake``,
  ``assumptions``, ``provider``, ``host``, ``cost``, ``evals``, ``owner``
  (plus optional ``mode``, ``non_goals``, ``kill_criteria``, ``runtime``,
  ``portability``, ``security_exceptions``, ``release``).

A sheet must complete every profile it starts: if any section unique to a
profile is present, all of that profile's required sections must be present
and valid. A sheet with sections from neither profile is rejected. Unknown
extra fields are allowed (the schema does not forbid them), but every known
section that is present is type-checked, including ``intake.decisions``,
numeric ``cost``/``operations.budgets`` values, the recorded provider/host,
and ``assumptions`` as a list of strings.

Usage:
    validate_build_sheet.py [PATH]     # PATH omitted or "-" reads stdin

Exit codes: 0 = valid, 1 = validation errors (all listed on stderr),
2 = usage / unreadable input / malformed JSON.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

# Required sections per profile, and the sections that mark a sheet as
# having started that profile. Shared names (agent/tools/data) are not
# markers: they appear in both shapes with different strictness.
S13_REQUIRED = ("verified_on", "agent", "providers", "tools",
                "guardrails", "data", "operations")
S13_MARKERS = ("verified_on", "providers", "guardrails", "operations")
S16_REQUIRED = ("outcome_contract", "intake", "assumptions", "provider",
                "host", "cost", "evals", "owner")
S16_MARKERS = ("outcome_contract", "intake", "assumptions", "provider",
               "host", "cost", "evals", "owner")

ROLES = ("primary", "fallback", "local", "eval")
AUTH_TYPES = ("api_key", "oauth", "iam", "workload_identity", "mtls",
              "none_local")
STATE_MODES = ("stateless_replay", "provider_state", "sdk_session",
               "managed_session")
CAPABILITY_STATES = ("verified", "unsupported", "beta", "verify_at_launch")
SIDE_EFFECTS = ("read", "write_reversible", "write_irreversible",
                "external_send", "spend")
APPROVALS = ("never", "policy", "always")
TRACE_CAPTURE = ("off", "redacted", "on")
CONFIRM_BACK = ("pending", "approved")
PORTABILITY = ("tested", "untested")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


class _Checker:
    """Collects ``path: message`` errors instead of failing on the first."""

    def __init__(self) -> None:
        self.errors: list[str] = []

    def err(self, path: str, message: str) -> None:
        self.errors.append(f"{path}: {message}")

    def is_dict(self, path: str, value: Any) -> bool:
        if not isinstance(value, dict):
            self.err(path, f"must be an object, got {_type_name(value)}")
            return False
        return True

    def is_list(self, path: str, value: Any) -> bool:
        if not isinstance(value, list):
            self.err(path, f"must be an array, got {_type_name(value)}")
            return False
        return True

    def require(self, path: str, obj: dict, fields: tuple[str, ...]) -> None:
        for field in fields:
            if field not in obj:
                self.err(f"{path}.{field}" if path else field,
                         "required field is missing")

    def string(self, path: str, value: Any, *, nonempty: bool = True) -> bool:
        if not isinstance(value, str):
            self.err(path, f"must be a string, got {_type_name(value)}")
            return False
        if nonempty and not value.strip():
            self.err(path, "must be a non-empty string (recorded value is blank)")
            return False
        return True

    def opt_string(self, path: str, obj: dict, field: str,
                   *, nonempty: bool = True) -> None:
        if field in obj:
            self.string(f"{path}.{field}", obj[field], nonempty=nonempty)

    def enum(self, path: str, value: Any, allowed: tuple[str, ...]) -> None:
        if value not in allowed:
            self.err(path, f"must be one of {', '.join(allowed)}; "
                           f"got {value!r}")

    def date(self, path: str, value: Any, *, allow_future: bool = False) -> None:
        if not self.string(path, value):
            return
        if not _DATE_RE.match(value):
            self.err(path, f"must be a date in YYYY-MM-DD form, got {value!r}")
            return
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            self.err(path, f"is not a real calendar date: {value!r}")
            return
        if not allow_future and parsed > date.today():
            self.err(path, f"is in the future ({value}); a verification "
                           "date cannot be after today")

    def opt_date_or_null(self, path: str, obj: dict, field: str) -> None:
        if field in obj and obj[field] is not None:
            self.date(f"{path}.{field}", obj[field],
                      allow_future=field == "deprecation_date")

    def number(self, path: str, value: Any, *, minimum: float = 0.0,
               exclusive_minimum: bool = False,
               maximum: float | None = None) -> bool:
        # bool is a subclass of int: True is not a budget.
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            self.err(path, f"must be a number, got {_type_name(value)} "
                           f"({value!r})")
            return False
        if not math.isfinite(value):
            self.err(path, f"must be a finite number, got {value!r}")
            return False
        if exclusive_minimum and value <= minimum:
            self.err(path, f"must be greater than {minimum:g}, got {value:g}")
            return False
        if not exclusive_minimum and value < minimum:
            self.err(path, f"must be at least {minimum:g}, got {value:g}")
            return False
        if maximum is not None and value > maximum:
            self.err(path, f"must be at most {maximum:g}, got {value:g}")
            return False
        return True

    def string_list(self, path: str, value: Any) -> None:
        if not self.is_list(path, value):
            return
        for i, item in enumerate(value):
            self.string(f"{path}[{i}]", item)

    def string_map(self, path: str, value: Any,
                   values: tuple[str, ...] | None = None) -> None:
        if not self.is_dict(path, value):
            return
        for key, item in value.items():
            if values is None:
                self.string(f"{path}.{key}", item)
            else:
                self.enum(f"{path}.{key}", item, values)


# --------------------------------------------------------------------------
# Section 13 profile (references/provider-adapters.md)
# --------------------------------------------------------------------------

def _check_agent(c: _Checker, agent: Any) -> None:
    if not c.is_dict("agent", agent):
        return
    c.require("agent", agent, ("name", "version", "artifact_hash"))
    for field in ("name", "version", "artifact_hash"):
        c.opt_string("agent", agent, field)
    c.opt_string("agent", agent, "prompts_version")
    if "skills" in agent and c.is_list("agent.skills", agent["skills"]):
        for i, skill in enumerate(agent["skills"]):
            path = f"agent.skills[{i}]"
            if c.is_dict(path, skill):
                c.require(path, skill, ("name", "version", "hash"))
                for field in ("name", "version", "hash"):
                    c.opt_string(path, skill, field)


def _check_provider_entry(c: _Checker, i: int, entry: Any) -> None:
    path = f"providers[{i}]"
    if not c.is_dict(path, entry):
        return
    c.require(path, entry, ("role", "provider", "platform", "api_surface",
                            "model_id", "auth", "region", "capabilities",
                            "retention", "sources"))
    if "role" in entry:
        c.enum(f"{path}.role", entry["role"], ROLES)
    for field in ("provider", "platform", "api_surface", "model_id", "region"):
        c.opt_string(path, entry, field)
    if "sdk" in entry and c.is_dict(f"{path}.sdk", entry["sdk"]):
        c.opt_string(f"{path}.sdk", entry["sdk"], "name")
        c.opt_string(f"{path}.sdk", entry["sdk"], "version")
    if "model_snapshot" in entry and entry["model_snapshot"] is not None:
        c.string(f"{path}.model_snapshot", entry["model_snapshot"])
    c.opt_date_or_null(path, entry, "deprecation_date")
    c.opt_date_or_null(path, entry, "pricing_verified_on")
    if "auth" in entry and c.is_dict(f"{path}.auth", entry["auth"]):
        auth = entry["auth"]
        c.require(f"{path}.auth", auth, ("type",))
        if "type" in auth:
            c.enum(f"{path}.auth.type", auth["type"], AUTH_TYPES)
        # Secret *reference* only; the sheet is checked in, no raw secrets.
        c.opt_string(f"{path}.auth", auth, "secret_ref")
    if "state_mode" in entry:
        c.enum(f"{path}.state_mode", entry["state_mode"], STATE_MODES)
    if "reasoning_map" in entry:
        c.string_map(f"{path}.reasoning_map", entry["reasoning_map"])
    if "capabilities" in entry:
        if isinstance(entry["capabilities"], dict) and not entry["capabilities"]:
            c.err(f"{path}.capabilities",
                  "must record at least one verified capability")
        c.string_map(f"{path}.capabilities", entry["capabilities"],
                     values=CAPABILITY_STATES)
    if "retention" in entry:
        if isinstance(entry["retention"], dict) and not entry["retention"]:
            c.err(f"{path}.retention",
                  "must record the retention terms that were verified")
        c.string_map(f"{path}.retention", entry["retention"])
    if "beta_headers" in entry:
        c.string_list(f"{path}.beta_headers", entry["beta_headers"])
    if "sources" in entry and c.is_list(f"{path}.sources", entry["sources"]):
        if not entry["sources"]:
            c.err(f"{path}.sources",
                  "must list at least one source URL the claims were "
                  "verified against")
        for j, source in enumerate(entry["sources"]):
            spath = f"{path}.sources[{j}]"
            if c.string(spath, source):
                parsed = urlparse(source)
                if parsed.scheme not in ("http", "https") or not parsed.netloc:
                    c.err(spath, f"must be an http(s) URL, got {source!r}")


def _check_tools_s13(c: _Checker, tools: Any) -> None:
    if not c.is_list("tools", tools):
        return
    for i, tool in enumerate(tools):
        path = f"tools[{i}]"
        if not c.is_dict(path, tool):
            continue
        c.require(path, tool, ("name", "version", "side_effect_class",
                               "approval"))
        c.opt_string(path, tool, "name")
        c.opt_string(path, tool, "version")
        if "side_effect_class" in tool:
            c.enum(f"{path}.side_effect_class", tool["side_effect_class"],
                   SIDE_EFFECTS)
        if "approval" in tool:
            c.enum(f"{path}.approval", tool["approval"], APPROVALS)
            if (tool.get("side_effect_class") in
                    ("write_irreversible", "external_send", "spend")
                    and tool["approval"] == "never"):
                c.err(f"{path}.approval",
                      "a write-irreversible/external-send/spend tool "
                      "cannot have approval 'never'")
        c.opt_string(path, tool, "hosted_by")


def _check_operations(c: _Checker, operations: Any) -> None:
    if not c.is_dict("operations", operations):
        return
    c.require("operations", operations,
              ("budgets", "contract_tests", "evals"))
    if "budgets" in operations and c.is_dict("operations.budgets",
                                              operations["budgets"]):
        budgets = operations["budgets"]
        if not budgets:
            c.err("operations.budgets",
                  "must record at least one numeric budget cap "
                  "(e.g. max_turns, deadline_seconds); an empty object "
                  "caps nothing")
        for key, value in budgets.items():
            c.number(f"operations.budgets.{key}", value,
                     exclusive_minimum=True)
    c.opt_string("operations", operations, "contract_tests")
    c.opt_string("operations", operations, "evals")
    c.opt_string("operations", operations, "otel_conventions_version")


# --------------------------------------------------------------------------
# Section 16 profile (SKILL.md)
# --------------------------------------------------------------------------

def _check_intake(c: _Checker, intake: Any) -> None:
    if not c.is_dict("intake", intake):
        return
    c.require("intake", intake, ("decisions", "confirm_back"))
    if "confirm_back" in intake:
        c.enum("intake.confirm_back", intake["confirm_back"], CONFIRM_BACK)
        if intake["confirm_back"] == "pending":
            c.err("intake.confirm_back",
                  "is 'pending'; the confirm-back card must be approved "
                  "before launch")
    if "decisions" not in intake:
        return
    if not c.is_list("intake.decisions", intake["decisions"]):
        return
    for i, decision in enumerate(intake["decisions"]):
        path = f"intake.decisions[{i}]"
        if isinstance(decision, str):
            c.string(path, decision)
        elif isinstance(decision, dict):
            if not any(k in decision
                       for k in ("decision", "question", "topic")):
                c.err(path, "decision object must name what was decided "
                            "(a 'decision', 'question' or 'topic' field), "
                            "or use a plain string per decision")
            for key in ("decision", "question", "topic", "choice", "value",
                        "answer", "why", "source"):
                if key in decision and not isinstance(decision[key],
                                                      (str, int, float, bool)):
                    c.err(f"{path}.{key}",
                          f"must be a string or number, "
                          f"got {_type_name(decision[key])}")
                elif key in decision and isinstance(decision[key], str):
                    c.string(f"{path}.{key}", decision[key])
        else:
            c.err(path, f"each decision must be a string or an object, "
                        f"got {_type_name(decision)}")


def _check_recorded(c: _Checker, path: str, section: Any,
                    required: tuple[str, ...]) -> None:
    """provider/host: name plus the dated source it was verified against."""
    if not c.is_dict(path, section):
        return
    c.require(path, section, required)
    for field in required:
        if field == "checked":
            if "checked" in section:
                c.date(f"{path}.checked", section["checked"])
        elif field == "source":
            if "source" in section and c.string(f"{path}.source", section["source"]):
                parsed = urlparse(section["source"])
                if parsed.scheme not in ("http", "https") or not parsed.netloc:
                    c.err(f"{path}.source",
                          f"must be an http(s) URL, got {section['source']!r}")
        else:
            c.opt_string(path, section, field)


def _check_cost(c: _Checker, cost: Any) -> None:
    if not c.is_dict("cost", cost):
        return
    c.require("cost", cost,
              ("per_run_p50", "per_run_p95", "monthly_ceiling"))
    ok = {}
    for field in ("per_run_p50", "per_run_p95", "monthly_ceiling"):
        if field in cost:
            ok[field] = c.number(f"cost.{field}", cost[field])
    if ok.get("per_run_p50") and ok.get("per_run_p95") \
            and cost["per_run_p95"] < cost["per_run_p50"]:
        c.err("cost.per_run_p95",
              f"({cost['per_run_p95']:g}) is below cost.per_run_p50 "
              f"({cost['per_run_p50']:g}); p95 cannot be cheaper than p50")
    if "caps" in cost and c.is_dict("cost.caps", cost["caps"]):
        for key, value in cost["caps"].items():
            c.number(f"cost.caps.{key}", value)


def _check_evals_s16(c: _Checker, evals: Any) -> None:
    if not c.is_dict("evals", evals):
        return
    c.require("evals", evals, ("capability", "regression", "pass_rate"))
    c.opt_string("evals", evals, "capability")
    c.opt_string("evals", evals, "regression")
    if "pass_rate" in evals:
        # Fraction (0-1) or percent (0-100) are both seen in the wild;
        # reject only values that are neither.
        c.number("evals.pass_rate", evals["pass_rate"],
                 exclusive_minimum=True, maximum=100.0)


# --------------------------------------------------------------------------
# Whole sheet
# --------------------------------------------------------------------------

def validate(sheet: Any) -> list[str]:
    """Return a list of ``path: message`` errors; empty means valid."""
    c = _Checker()
    if not isinstance(sheet, dict):
        return [f"<root>: build sheet must be a JSON object, "
                f"got {_type_name(sheet)}"]

    has_s13 = any(k in sheet for k in S13_MARKERS)
    has_s16 = any(k in sheet for k in S16_MARKERS)
    if not has_s13 and not has_s16:
        c.err("<root>",
              "no recognised build-sheet sections; expected the section 13 "
              f"sheet ({', '.join(S13_REQUIRED)}) and/or the SKILL.md "
              f"section 16 record ({', '.join(S16_REQUIRED)})")
        return c.errors
    if has_s13:
        c.require("", sheet, S13_REQUIRED)
    if has_s16:
        c.require("", sheet, S16_REQUIRED)

    # --- section 13 sections ---
    if "verified_on" in sheet:
        c.date("verified_on", sheet["verified_on"])
    if "agent" in sheet:
        if has_s13:
            _check_agent(c, sheet["agent"])
        else:
            c.is_dict("agent", sheet["agent"])
    if "providers" in sheet and c.is_list("providers", sheet["providers"]):
        if not sheet["providers"]:
            c.err("providers",
                  "must record at least one provider; an empty array "
                  "records no provider decision")
        for i, entry in enumerate(sheet["providers"]):
            _check_provider_entry(c, i, entry)
        roles = [e.get("role") for e in sheet["providers"]
                 if isinstance(e, dict)]
        if sheet["providers"] and not any(r in ("primary", "local")
                                          for r in roles):
            c.err("providers",
                  "must include a 'primary' (or 'local') provider; "
                  "fallback/eval entries alone record no provider "
                  "actually serving traffic")
    if "tools" in sheet:
        if has_s13:
            _check_tools_s13(c, sheet["tools"])
        elif c.is_list("tools", sheet["tools"]):
            for i, tool in enumerate(sheet["tools"]):
                if isinstance(tool, str):
                    c.string(f"tools[{i}]", tool)
                elif isinstance(tool, dict):
                    c.opt_string(f"tools[{i}]", tool, "name")
                else:
                    c.err(f"tools[{i}]",
                          f"must be a string or an object, "
                          f"got {_type_name(tool)}")
    if "protocols" in sheet and c.is_dict("protocols", sheet["protocols"]):
        c.opt_string("protocols", sheet["protocols"], "mcp_revision")
        c.opt_string("protocols", sheet["protocols"], "a2a_version")
    if "guardrails" in sheet:
        if isinstance(sheet["guardrails"], dict) and not sheet["guardrails"]:
            c.err("guardrails", "must record at least one guardrail; "
                                "an empty object guards nothing")
        c.string_map("guardrails", sheet["guardrails"])
    if "data" in sheet:
        if has_s13:
            if c.is_dict("data", sheet["data"]):
                c.require("data", sheet["data"], ("residency", "zdr"))
                c.opt_string("data", sheet["data"], "residency")
                c.opt_string("data", sheet["data"], "zdr")
                if "trace_content_capture" in sheet["data"]:
                    c.enum("data.trace_content_capture",
                           sheet["data"]["trace_content_capture"],
                           TRACE_CAPTURE)
        else:
            c.is_dict("data", sheet["data"])
    if "operations" in sheet:
        _check_operations(c, sheet["operations"])

    # --- section 16 sections ---
    if "mode" in sheet:
        c.string("mode", sheet["mode"])
    if "outcome_contract" in sheet \
            and c.is_dict("outcome_contract", sheet["outcome_contract"]):
        if not sheet["outcome_contract"]:
            c.err("outcome_contract",
                  "must record the outcome contract (job, done-when bar, "
                  "budget); an empty object records no contract")
    if "intake" in sheet:
        _check_intake(c, sheet["intake"])
    if "assumptions" in sheet:
        # One string per assumption (references/interactive-intake.md).
        c.string_list("assumptions", sheet["assumptions"])
    for field in ("non_goals", "kill_criteria", "security_exceptions"):
        if field in sheet:
            c.string_list(field, sheet[field])
    if "provider" in sheet:
        _check_recorded(c, "provider", sheet["provider"],
                        ("name", "model_snapshot", "source", "checked"))
        if isinstance(sheet["provider"], dict):
            c.opt_string("provider", sheet["provider"], "fallback",
                         nonempty=False)
            if "scorecard" in sheet["provider"]:
                c.is_dict("provider.scorecard", sheet["provider"]["scorecard"])
    if "runtime" in sheet:
        c.string("runtime", sheet["runtime"])
    if "host" in sheet:
        _check_recorded(c, "host", sheet["host"],
                        ("name", "source", "checked"))
    if "cost" in sheet:
        _check_cost(c, sheet["cost"])
    if "evals" in sheet:
        _check_evals_s16(c, sheet["evals"])
    if "portability" in sheet:
        c.enum("portability", sheet["portability"], PORTABILITY)
    if "release" in sheet and c.is_dict("release", sheet["release"]):
        release = sheet["release"]
        c.require("release", release, ("rollback", "kill_switch"))
        c.opt_string("release", release, "id")
        c.opt_string("release", release, "rollback")
        c.opt_string("release", release, "kill_switch")
    if "owner" in sheet:
        c.string("owner", sheet["owner"])

    _scan_placeholders_and_secrets(c, sheet, "")
    return c.errors


_PLACEHOLDER_RE = re.compile(
    r"VERIFY-AT-LAUNCH|PINNED-AT-LAUNCH|PLACEHOLDER|\bTODO\b|\bTBD\b|<[^>]{1,60}>")
_SECRET_RE = re.compile(
    r"sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----")


def _scan_placeholders_and_secrets(c: _Checker, node: Any, path: str) -> None:
    """A launch sheet with placeholders or a raw secret is not launch-ready."""
    if isinstance(node, dict):
        for key, value in node.items():
            _scan_placeholders_and_secrets(c, value, f"{path}.{key}" if path else key)
    elif isinstance(node, list):
        for i, value in enumerate(node):
            _scan_placeholders_and_secrets(c, value, f"{path}[{i}]")
    elif isinstance(node, str):
        if _PLACEHOLDER_RE.search(node):
            c.err(path, "still contains a placeholder; fill the real "
                        "verified value before launch")
        if _SECRET_RE.search(node):
            c.err(path, "looks like a raw secret; record a secret "
                        "reference, never the secret itself")


def _load(text: str) -> tuple[Any, list[str]]:
    """Parse JSON, rejecting duplicate keys and NaN/Infinity literals."""
    duplicates: list[str] = []

    def no_duplicates(pairs: list) -> dict:
        obj = {}
        for key, value in pairs:
            if key in obj:
                duplicates.append(key)
            obj[key] = value
        return obj

    def no_constants(name: str) -> Any:
        raise ValueError(f"invalid JSON constant {name!r} "
                         "(NaN/Infinity are not valid JSON numbers)")

    sheet = json.loads(text, object_pairs_hook=no_duplicates,
                       parse_constant=no_constants)
    errors = [f"<root>: duplicate key {key!r} in JSON object; "
              "later value silently overwrites the earlier one"
              for key in duplicates]
    return sheet, errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate a build-sheet.json (provider-adapters.md "
                    "section 13 and/or SKILL.md section 16 shape). "
                    "Exit 0 valid, 1 validation errors, 2 unreadable or "
                    "malformed input.")
    parser.add_argument("path", nargs="?", default="-",
                        help="build sheet to check; omitted or '-' reads "
                             "stdin")
    args = parser.parse_args(argv)

    if args.path == "-":
        if sys.stdin.isatty():
            parser.error("no build sheet given: pass a PATH or pipe JSON "
                         "on stdin")
        source, text = "<stdin>", sys.stdin.read()
    else:
        source = args.path
        try:
            text = Path(args.path).read_text(encoding="utf-8")
        except OSError as exc:
            print(f"error: cannot read {args.path}: {exc.strerror or exc}",
                  file=sys.stderr)
            return 2
        except UnicodeDecodeError as exc:
            print(f"error: {args.path} is not valid UTF-8: {exc}",
                  file=sys.stderr)
            return 2

    try:
        sheet, errors = _load(text)
    except json.JSONDecodeError as exc:
        print(f"error: {source} is not valid JSON: {exc.msg} "
              f"(line {exc.lineno}, column {exc.colno})", file=sys.stderr)
        return 2
    except ValueError as exc:  # NaN/Infinity via parse_constant
        print(f"error: {source} is not valid JSON: {exc}", file=sys.stderr)
        return 2

    errors += validate(sheet)
    if errors:
        for error in errors:
            print(f"error: {error}", file=sys.stderr)
        print(f"{source}: build sheet INVALID "
              f"({len(errors)} error{'s' if len(errors) != 1 else ''})",
              file=sys.stderr)
        return 1
    print(f"OK: {source} is a valid build sheet")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
