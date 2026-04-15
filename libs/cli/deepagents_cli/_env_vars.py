"""Canonical registry of `VELOCITY_ENGINE_CLI_*` environment variables.

Every env var the CLI reads whose name starts with `VELOCITY_ENGINE_CLI_` must
be defined here as a module-level constant.  A drift-detection test
(`tests/unit_tests/test_env_vars.py`) fails when a bare string literal
like `"VELOCITY_ENGINE_CLI_FOO"` appears in source code instead of a constant
imported from this module.

Import the short-name constants (e.g. `AUTO_UPDATE`, `DEBUG`) and pass them
to `os.environ.get()` instead of using raw string literals. If the env var is
ever renamed, only the value here changes.

!!! note

    `resolve_env_var` also supports a dynamic prefix override for API keys
    and provider credentials: setting `VELOCITY_ENGINE_CLI_{NAME}` takes priority
    over `{NAME}`.  For example, `VELOCITY_ENGINE_CLI_OPENAI_API_KEY` overrides
    `OPENAI_API_KEY`. Only call sites that use `resolve_env_var` benefit from
    this -- direct `os.environ.get` lookups (like the constants below) do not.
    Dynamic overrides are not listed here because they mirror third-party
    variable names.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Constants — import these instead of bare string literals.
# Keep alphabetically sorted by constant name.
# ---------------------------------------------------------------------------

AUTO_UPDATE = "VELOCITY_ENGINE_CLI_AUTO_UPDATE"
"""Enable automatic CLI updates ('1', 'true', or 'yes')."""

DEBUG = "VELOCITY_ENGINE_CLI_DEBUG"
"""Enable verbose debug logging to a file."""

DEBUG_FILE = "VELOCITY_ENGINE_CLI_DEBUG_FILE"
"""Path for the debug log file (default: `/tmp/velocity_engine_debug.log`)."""

EXTRA_SKILLS_DIRS = "VELOCITY_ENGINE_CLI_EXTRA_SKILLS_DIRS"
"""Colon-separated paths added to the skill containment allowlist."""

LANGSMITH_PROJECT = "VELOCITY_ENGINE_CLI_LANGSMITH_PROJECT"
"""Override LangSmith project name for agent traces."""

NO_UPDATE_CHECK = "VELOCITY_ENGINE_CLI_NO_UPDATE_CHECK"
"""Disable automatic update checking when set."""

SERVER_ENV_PREFIX = "VELOCITY_ENGINE_CLI_SERVER_"
"""Environment variable prefix used to pass CLI config to the server subprocess."""

SHELL_ALLOW_LIST = "VELOCITY_ENGINE_CLI_SHELL_ALLOW_LIST"
"""Comma-separated shell commands to allow (or 'recommended'/'all')."""

USER_ID = "VELOCITY_ENGINE_CLI_USER_ID"
"""Attach a user identifier to LangSmith trace metadata."""
