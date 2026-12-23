"""Import-time startup behaviour of examples/render-agent/app.py.

The last lines of app.py run ``validate_config()`` at import and re-raise a
failure as ``RuntimeError: invalid configuration: ...`` (lines 1482-1485).
That path cannot be exercised in-process: conftest has already imported the
module successfully, and re-importing it here would fight the Prometheus
registry and the shared fixtures. So each case runs a fresh interpreter
(``sys.executable`` -- the venv python when the suite is run from the venv)
that imports ``app`` from examples/render-agent under a controlled env.

Coverage note: lines executed in the child process do NOT count toward the
parent process's coverage numbers (no coverage subprocess plumbing is
configured). The value here is behaviour regression -- a bad operator config
must fail the process at startup with the RuntimeError, and a valid mock
config must import cleanly with a callable health function -- not a coverage
percentage bump for lines 1484-1485.

Deterministic and offline: the child env is built from scratch (only a small
allowlist of OS variables is inherited, so no provider key, limit, or Redis
URL from a developer shell or CI job can leak in), the provider is mock or
invalid, nothing connects anywhere, and every subprocess has a timeout.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "examples" / "render-agent"

# Printed by the child only after `import app` (and thus the import-time
# validate_config call) has succeeded. Its absence proves startup failed
# before any application code ran.
STARTUP_MARKER = "STARTUP_OK"

_CHILD_CODE = (
    "import json\n"
    "import app\n"
    "app.validate_config()\n"
    f"print({STARTUP_MARKER!r})\n"
    "print(json.dumps(app.health(), sort_keys=True))\n"
    "print(json.dumps(sorted(route.path for route in app.app.routes)))\n"
)

# OS variables a fresh interpreter may legitimately need. Everything else --
# in particular every service variable app.py reads (PROVIDER, *_MODEL,
# AGENT_API_KEYS, REDIS_URL, limits, provider keys, ...) -- is deliberately
# not inherited, so each test's env below is the child's complete config.
_INHERITED_ENV_VARS = ("PATH", "SystemRoot", "TEMP", "TMP", "LANG", "LC_ALL")


def run_startup(env_overrides):
    """Import app in a subprocess under exactly ``env_overrides`` config."""
    env = {name: os.environ[name] for name in _INHERITED_ENV_VARS if name in os.environ}
    env.update(
        {
            # Pin the import to the example app: an inherited PYTHONPATH
            # could otherwise shadow `app` with an unrelated module.
            "PYTHONPATH": str(APP_DIR),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    env.update(env_overrides)
    try:
        return subprocess.run(
            [sys.executable, "-c", _CHILD_CODE],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=APP_DIR,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        pytest.fail(f"startup subprocess timed out after {exc.timeout}s; stdout={exc.stdout!r} stderr={exc.stderr!r}")


# ------------------------------------------------------------ invalid config
@pytest.mark.parametrize(
    "env_overrides,cause,detail",
    [
        # ValueError branch: _provider() rejects an unknown PROVIDER.
        (
            {"PROVIDER": "bogus-provider"},
            "ValueError",
            "Unsupported PROVIDER: bogus-provider",
        ),
        # ConfigError branch: a numeric limit outside its allowed range.
        (
            {"PROVIDER": "mock", "MAX_TOKENS": "0"},
            "ConfigError",
            "MAX_TOKENS must be between 1 and 32768",
        ),
        # ConfigError branch: malformed auth config must also fail fast,
        # not surface as a per-request 500 after a "successful" deploy.
        (
            {"PROVIDER": "mock", "AGENT_API_KEYS": "not-json"},
            "ConfigError",
            "AGENT_API_KEYS must be a JSON object",
        ),
    ],
)
def test_invalid_config_fails_import_with_runtime_error(env_overrides, cause, detail):
    result = run_startup(env_overrides)

    assert result.returncode != 0
    # Startup died at import: the post-import marker/health never printed.
    assert STARTUP_MARKER not in result.stdout
    # The import-time guard wraps the original error in a RuntimeError and
    # chains it (`from exc`), so both layers are visible to the operator.
    assert f"RuntimeError: invalid configuration: {detail}" in result.stderr
    assert f"{cause}: {detail}" in result.stderr


# -------------------------------------------------------------- valid config
def test_valid_mock_config_imports_and_health_is_callable():
    result = run_startup(
        {
            "PROVIDER": "mock",
            "REQUIRE_API_KEY": "false",
            "MAX_TOKENS": "512",
            "RATE_LIMIT_REQUESTS_PER_MINUTE": "60",
        }
    )

    assert result.returncode == 0, result.stderr
    lines = result.stdout.strip().splitlines()
    assert lines[0] == STARTUP_MARKER
    assert json.loads(lines[1]) == {"status": "ok"}
    routes = json.loads(lines[2])
    assert "/health" in routes
    assert "/run" in routes
    assert "/stream" in routes


def test_default_config_imports_without_any_service_env():
    # No PROVIDER at all: the documented default (mock) must start cleanly,
    # so a bare `uvicorn app:app` smoke run works with zero configuration.
    result = run_startup({})

    assert result.returncode == 0, result.stderr
    lines = result.stdout.strip().splitlines()
    assert lines[0] == STARTUP_MARKER
    assert json.loads(lines[1]) == {"status": "ok"}
