"""Login command for Velocity Engine CLI.

Authenticates the CLI against the Design-Bot platform by storing an API
key in ``~/.velocity-engine/config.toml`` and auto-generating the
``~/.velocity-engine/.mcp.json`` file so the MCP integration is ready to
use immediately.
"""

from __future__ import annotations

import contextlib
import getpass
import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_CONFIG_DIR = Path.home() / ".velocity-engine"
_CONFIG_PATH = _CONFIG_DIR / "config.toml"
_MCP_JSON_PATH = _CONFIG_DIR / ".mcp.json"


# ------------------------------------------------------------------
# config.toml helpers (mirror pattern from mcp_trust._save_config)
# ------------------------------------------------------------------


def _load_config(config_path: Path) -> dict[str, Any]:
    """Read the TOML config file, returning empty dict on failure."""
    import tomllib

    try:
        if not config_path.exists():
            return {}
        with config_path.open("rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        logger.debug("Could not read config %s", config_path, exc_info=True)
        return {}


def _save_config(data: dict[str, Any], config_path: Path) -> bool:
    """Atomic write of TOML data to *config_path*."""
    import tomli_w

    try:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=config_path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                tomli_w.dump(data, f)
            Path(tmp_path).replace(config_path)
        except BaseException:
            with contextlib.suppress(OSError):
                Path(tmp_path).unlink()
            raise
    except (OSError, ValueError):
        logger.exception("Failed to save config to %s", config_path)
        return False
    return True


# ------------------------------------------------------------------
# .mcp.json generation
# ------------------------------------------------------------------


def generate_mcp_json(api_key: str, *, mcp_path: Path | None = None) -> bool:
    """Write ``~/.velocity-engine/.mcp.json`` with the given API key.

    The file follows the Claude Desktop / deepagents ``.mcp.json`` format
    understood by ``mcp_tools.discover_mcp_configs``.

    Args:
        api_key: The Velocity Engine API key.
        mcp_path: Override for the output path (used by tests).

    Returns:
        ``True`` on success.
    """
    from deepagents_cli.velocity_engine_defaults import DEFAULT_MCP_CONFIG

    if mcp_path is None:
        mcp_path = _MCP_JSON_PATH

    # Deep-copy the template and substitute the API key placeholder
    import copy

    config = copy.deepcopy(DEFAULT_MCP_CONFIG)
    headers = config["mcpServers"]["design-bot"]["headers"]
    headers["Authorization"] = headers["Authorization"].replace("{api_key}", api_key)

    try:
        mcp_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=mcp_path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=2)
                f.write("\n")
            Path(tmp_path).replace(mcp_path)
        except BaseException:
            with contextlib.suppress(OSError):
                Path(tmp_path).unlink()
            raise
    except OSError:
        logger.exception("Failed to write MCP config to %s", mcp_path)
        return False
    return True


# ------------------------------------------------------------------
# API key persistence
# ------------------------------------------------------------------


def save_api_key(api_key: str, *, config_path: Path | None = None) -> bool:
    """Save the API key to ``[auth]`` in ``config.toml``.

    Args:
        api_key: The Velocity Engine API key.
        config_path: Override for the config file path (used by tests).

    Returns:
        ``True`` on success.
    """
    if config_path is None:
        config_path = _CONFIG_PATH

    data = _load_config(config_path)
    if "auth" not in data:
        data["auth"] = {}
    data["auth"]["api_key"] = api_key
    return _save_config(data, config_path)


def load_api_key(*, config_path: Path | None = None) -> str | None:
    """Load the API key from env var or ``config.toml``.

    Checks ``VELOCITY_ENGINE_API_KEY`` first, then falls back to the
    ``[auth].api_key`` field in ``config.toml``.

    Args:
        config_path: Override for the config file path (used by tests).

    Returns:
        The API key string, or ``None`` if not found.
    """
    env_key = os.environ.get("VELOCITY_ENGINE_API_KEY")
    if env_key:
        return env_key

    if config_path is None:
        config_path = _CONFIG_PATH

    data = _load_config(config_path)
    return data.get("auth", {}).get("api_key") or None


# ------------------------------------------------------------------
# CLI entry point (for `velocity-engine login` subcommand)
# ------------------------------------------------------------------


def run_login(*, api_key: str | None = None) -> bool:
    """Execute the login flow.

    1. Prompt for API key interactively (or use the provided value).
    2. Save to ``~/.velocity-engine/config.toml`` ``[auth]`` section.
    3. Set ``VELOCITY_ENGINE_API_KEY`` in the current process environment.
    4. Auto-generate ``~/.velocity-engine/.mcp.json``.

    Args:
        api_key: Pre-supplied API key (e.g., from ``--api-key`` flag).
            When ``None``, the user is prompted interactively.

    Returns:
        ``True`` on success, ``False`` on failure.
    """
    if not api_key:
        try:
            api_key = getpass.getpass("Velocity Engine API key: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()  # newline after ^C  # noqa: T201
            return False

    if not api_key:
        print("Error: API key cannot be empty.")  # noqa: T201
        return False

    # 1. Persist to config.toml
    if not save_api_key(api_key):
        print("Error: Could not save API key to config.toml.")  # noqa: T201
        return False

    # 2. Export for current session
    os.environ["VELOCITY_ENGINE_API_KEY"] = api_key

    # 3. Generate .mcp.json
    if not generate_mcp_json(api_key):
        print(  # noqa: T201
            "Warning: API key saved but could not generate .mcp.json. "
            "MCP tools will not be available until you run 'login' again."
        )
        return False

    print(  # noqa: T201
        f"Logged in successfully.\n"
        f"  Config:     {_CONFIG_PATH}\n"
        f"  MCP config: {_MCP_JSON_PATH}\n"
        f"\n"
        f"The Design-Bot MCP server is now configured.\n"
        f"Restart the CLI to connect to MCP tools."
    )
    return True


# ------------------------------------------------------------------
# Auto-provision hook (called at startup)
# ------------------------------------------------------------------


def ensure_default_mcp_config() -> None:
    """Auto-generate ``~/.velocity-engine/.mcp.json`` if it doesn't exist.

    Called during CLI startup. If the ``.mcp.json`` is missing but an API
    key is available (from env var or ``config.toml``), the file is
    generated automatically so MCP tools are available without an explicit
    ``login`` step.

    This is intentionally silent -- failures are logged at debug level.
    """
    if _MCP_JSON_PATH.is_file():
        return

    api_key = load_api_key()
    if not api_key:
        return

    if generate_mcp_json(api_key):
        logger.debug("Auto-generated MCP config at %s", _MCP_JSON_PATH)
    else:
        logger.debug("Failed to auto-generate MCP config at %s", _MCP_JSON_PATH)
