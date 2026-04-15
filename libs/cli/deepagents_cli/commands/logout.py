"""Logout command for Velocity Engine CLI.

Removes all stored credentials from the OS keychain and deletes the
auto-generated ``.mcp.json`` configuration file.
"""

from __future__ import annotations

import contextlib
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_CONFIG_DIR = Path.home() / ".velocity-engine"
_MCP_JSON_PATH = _CONFIG_DIR / ".mcp.json"
_CONFIG_PATH = _CONFIG_DIR / "config.toml"


def run_logout() -> bool:
    """Execute the logout flow.

    1. Delete all credentials from the OS keychain.
    2. Remove the API key from ``config.toml``.
    3. Delete ``~/.velocity-engine/.mcp.json``.

    Returns:
        ``True`` on success.
    """
    from deepagents_cli.secure_store import delete_all_credentials

    # 1. Wipe keychain credentials
    delete_all_credentials()

    # 2. Remove API key from config.toml (keep other settings)
    _remove_api_key_from_config()

    # 3. Delete .mcp.json
    deleted_mcp = False
    if _MCP_JSON_PATH.is_file():
        with contextlib.suppress(OSError):
            _MCP_JSON_PATH.unlink()
            deleted_mcp = True

    # 4. Clear env var for current session
    import os

    os.environ.pop("VELOCITY_ENGINE_API_KEY", None)
    os.environ.pop("ANTHROPIC_API_KEY", None)
    os.environ.pop("OPENAI_API_KEY", None)
    os.environ.pop("GOOGLE_API_KEY", None)

    print("Logged out successfully.")  # noqa: T201
    if deleted_mcp:
        print(f"  Removed: {_MCP_JSON_PATH}")  # noqa: T201
    print("  Cleared credentials from keychain.")  # noqa: T201

    return True


def _remove_api_key_from_config() -> None:
    """Remove ``[auth].api_key`` from ``config.toml`` if present."""
    import tomllib

    import tomli_w

    try:
        if not _CONFIG_PATH.exists():
            return
        with _CONFIG_PATH.open("rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return

    auth = data.get("auth", {})
    if "api_key" not in auth:
        return

    del auth["api_key"]
    if not auth:
        del data["auth"]

    try:
        with _CONFIG_PATH.open("wb") as f:
            tomli_w.dump(data, f)
    except OSError:
        logger.debug("Failed to update config.toml", exc_info=True)
