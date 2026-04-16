"""Login command for Velocity Engine CLI.

Authenticates the CLI against the Velocity Engine platform via one of two
methods:

1. **Keycloak Device Authorization Grant** (default) — opens a browser for
   SSO authentication, exchanges the token for a platform API key.
2. **Direct API key** (``--api-key``) — accepts a pre-existing API key
   for CI or headless environments.

After authentication the flow:
- Stores the API key securely in the OS keychain via ``keyring``.
- Fetches the user's stored LLM provider keys from the server.
- Stores each provider key in the keychain.
- Generates ``~/.velocity-engine/.mcp.json`` (referencing the env-var,
  *not* embedding the key in plain text).
"""

from __future__ import annotations

import contextlib
import getpass
import json
import logging
import os
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_CONFIG_DIR = Path.home() / ".velocity-engine"
_CONFIG_PATH = _CONFIG_DIR / "config.toml"
_MCP_JSON_PATH = _CONFIG_DIR / ".mcp.json"


# ------------------------------------------------------------------
# config.toml helpers (kept for backward compat with existing callers)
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
# .mcp.json generation — env-var reference, NOT plain text secret
# ------------------------------------------------------------------


def generate_mcp_json(*, mcp_path: Path | None = None) -> bool:
    """Write ``~/.velocity-engine/.mcp.json`` with the actual API key.

    The file is written with 0600 permissions (owner-only) since it
    contains the API key. The key is read from the keychain or config.

    Args:
        mcp_path: Override for the output path (used by tests).

    Returns:
        ``True`` on success.
    """
    from deepagents_cli.velocity_engine_defaults import DEFAULT_MCP_CONFIG

    if mcp_path is None:
        mcp_path = _MCP_JSON_PATH

    # Load the API key
    api_key = load_api_key()
    if not api_key:
        api_key = os.environ.get("VELOCITY_ENGINE_API_KEY", "")

    import copy

    config = copy.deepcopy(DEFAULT_MCP_CONFIG)

    # Use the actual server URL (respects VELOCITY_ENGINE_SERVER_URL for dev)
    server_url = _get_server_url()
    config["mcpServers"]["design-bot"]["url"] = f"{server_url}/api/v1/mcp"

    # Write the actual API key (MCP clients don't expand env var references)
    headers = config["mcpServers"]["design-bot"]["headers"]
    headers["Authorization"] = f"Bearer {api_key}"

    try:
        mcp_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=mcp_path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=2)
                f.write("\n")
            Path(tmp_path).replace(mcp_path)
            mcp_path.chmod(0o600)
        except BaseException:
            with contextlib.suppress(OSError):
                Path(tmp_path).unlink()
            raise
    except OSError:
        logger.exception("Failed to write MCP config to %s", mcp_path)
        return False
    return True


# ------------------------------------------------------------------
# Server interaction helpers (stdlib urllib only)
# ------------------------------------------------------------------


def _get_server_url() -> str:
    """Return the platform server base URL."""
    from deepagents_cli.velocity_engine_defaults import DEFAULT_SERVER_URL

    return os.environ.get("VELOCITY_ENGINE_SERVER_URL", DEFAULT_SERVER_URL)


def _fetch_or_create_api_key(access_token: str) -> str | None:
    """Exchange a Keycloak access token for a Velocity Engine API key.

    Calls ``POST /api/v1/api-keys`` on the platform server.  If the user
    already has a key it is returned; otherwise the server creates one.

    Args:
        access_token: A valid Keycloak access token (Bearer).

    Returns:
        The API key string, or ``None`` on failure.
    """
    url = f"{_get_server_url()}/api/v1/api-keys"
    body = json.dumps({"name": "velocity-engine-cli"}).encode()

    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            data = json.loads(resp.read())
            return data.get("apiKey") or data.get("api_key") or data.get("key")
    except urllib.error.HTTPError as exc:
        # 409 Conflict → key already exists, try GET
        if exc.code == 409:  # noqa: PLR2004
            return _fetch_existing_api_key(access_token)
        logger.error("Failed to create API key: HTTP %s", exc.code)
        return None
    except Exception:  # noqa: BLE001
        logger.error("Failed to create API key", exc_info=True)
        return None


def _fetch_existing_api_key(access_token: str) -> str | None:
    """Retrieve the user's existing API key via ``GET /api/v1/api-keys``."""
    url = f"{_get_server_url()}/api/v1/api-keys"
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {access_token}"},
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            data = json.loads(resp.read())
            # Response may be a list of keys or a single object
            if isinstance(data, list) and data:
                return data[0].get("apiKey") or data[0].get("api_key") or data[0].get("key")
            if isinstance(data, dict):
                return data.get("apiKey") or data.get("api_key") or data.get("key")
    except Exception:  # noqa: BLE001
        logger.error("Failed to fetch existing API key", exc_info=True)
    return None


def _fetch_provider_keys(api_key: str) -> dict[str, str]:
    """Fetch stored LLM provider keys from the server.

    Calls ``GET /api/v1/credentials/provider-keys`` which returns
    decrypted keys for known LLM providers only. Requires valid auth.

    Args:
        api_key: Velocity Engine API key for authentication.

    Returns:
        Dict of ``provider_name`` -> ``api_key`` (e.g. ``{'anthropic': 'sk-...'}``).
        Empty dict on failure.
    """
    url = f"{_get_server_url()}/api/v1/credentials/provider-keys"
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {api_key}"},
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            data = json.loads(resp.read())
    except Exception:  # noqa: BLE001
        logger.debug("Could not fetch provider keys from server", exc_info=True)
        return {}

    if isinstance(data, dict):
        return {k: v for k, v in data.items() if isinstance(v, str) and v}
    return {}


# ------------------------------------------------------------------
# API key persistence — supports both keyring (preferred) and TOML fallback
# ------------------------------------------------------------------


def save_api_key(api_key: str, *, config_path: Path | None = None) -> bool:
    """Save the API key to the OS keychain (preferred) and ``config.toml``.

    Args:
        api_key: The Velocity Engine API key.
        config_path: Override for the config file path (used by tests).

    Returns:
        ``True`` on success.
    """
    from deepagents_cli.secure_store import store_credential

    # Primary: OS keychain
    stored_in_keyring = store_credential("api-key", api_key)

    # Fallback: config.toml (for environments without a keychain)
    if config_path is None:
        config_path = _CONFIG_PATH
    data = _load_config(config_path)
    if "auth" not in data:
        data["auth"] = {}
    data["auth"]["api_key"] = api_key
    stored_in_toml = _save_config(data, config_path)

    if not stored_in_keyring:
        logger.warning(
            "OS keychain unavailable; API key saved to config.toml only. "
            "Consider enabling a keychain backend for better security."
        )

    return stored_in_keyring or stored_in_toml


def load_api_key(*, config_path: Path | None = None) -> str | None:
    """Load the API key from env var, keychain, or ``config.toml``.

    Precedence:
    1. ``VELOCITY_ENGINE_API_KEY`` environment variable
    2. OS keychain (via ``keyring``)
    3. ``[auth].api_key`` in ``config.toml``

    Args:
        config_path: Override for the config file path (used by tests).

    Returns:
        The API key string, or ``None`` if not found.
    """
    # 1. Environment variable
    env_key = os.environ.get("VELOCITY_ENGINE_API_KEY")
    if env_key:
        return env_key

    # 2. OS keychain
    from deepagents_cli.secure_store import get_credential

    keyring_key = get_credential("api-key")
    if keyring_key:
        return keyring_key

    # 3. config.toml fallback
    if config_path is None:
        config_path = _CONFIG_PATH
    data = _load_config(config_path)
    return data.get("auth", {}).get("api_key") or None


_DOTENV_PATH = _CONFIG_DIR / ".env"

# Provider → env var mapping (must match what deepagents SDK reads)
_PROVIDER_ENV_MAP: dict[str, str] = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "google": "GOOGLE_API_KEY",
    "nvidia": "NVIDIA_API_KEY",
}


def _write_provider_keys_to_dotenv(keys: dict[str, str]) -> bool:
    """Write LLM provider keys to ``~/.velocity-engine/.env``.

    This file is loaded by both the CLI (via ``_load_dotenv``) and the
    LangGraph server child process, ensuring provider keys are available
    in all execution contexts.

    Preserves existing entries in the file that are not being overwritten.

    Args:
        keys: Dict of ``provider_name`` -> ``api_key``.

    Returns:
        ``True`` on success.
    """
    try:
        _CONFIG_DIR.mkdir(parents=True, exist_ok=True)

        # Read existing .env content
        existing_lines: list[str] = []
        existing_keys: set[str] = set()
        if _DOTENV_PATH.is_file():
            for line in _DOTENV_PATH.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped and not stripped.startswith("#") and "=" in stripped:
                    var_name = stripped.split("=", 1)[0].strip()
                    existing_keys.add(var_name)
                existing_lines.append(line)

        # Update or append provider keys
        new_lines: list[str] = []
        written_vars: set[str] = set()

        for line in existing_lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                var_name = stripped.split("=", 1)[0].strip()
                # Check if this line should be replaced with a new value
                replaced = False
                for provider, api_key in keys.items():
                    env_var = _PROVIDER_ENV_MAP.get(provider)
                    if env_var and var_name == env_var:
                        new_lines.append(f"{env_var}={api_key}")
                        written_vars.add(env_var)
                        replaced = True
                        break
                if not replaced:
                    new_lines.append(line)
            else:
                new_lines.append(line)

        # Append new keys that weren't already in the file
        for provider, api_key in keys.items():
            env_var = _PROVIDER_ENV_MAP.get(provider)
            if env_var and env_var not in written_vars and env_var not in existing_keys:
                new_lines.append(f"{env_var}={api_key}")

        _DOTENV_PATH.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        # Restrict permissions (owner-only read/write)
        _DOTENV_PATH.chmod(0o600)
        return True
    except OSError:
        logger.debug("Failed to write .env file", exc_info=True)
        return False


# ------------------------------------------------------------------
# CLI entry point (for `velocity-engine login` subcommand)
# ------------------------------------------------------------------


def run_login(*, api_key: str | None = None) -> bool:
    """Execute the login flow.

    Two modes:

    1. **Device flow** (default): Keycloak browser-based auth → exchange
       for API key → store in keychain → fetch provider keys.
    2. **Direct key** (``--api-key dk-xxx``): Store given key → fetch
       provider keys.

    Args:
        api_key: Pre-supplied API key (e.g. from ``--api-key`` flag).
            When ``None``, the Keycloak device flow is used.

    Returns:
        ``True`` on success, ``False`` on failure.
    """
    if not api_key:
        # Attempt Keycloak device flow first
        from deepagents_cli.keycloak_device_flow import device_flow_login

        token_data = device_flow_login()
        if token_data:
            access_token = token_data.get("access_token", "")
            # Exchange the access token for a platform API key
            api_key = _fetch_or_create_api_key(access_token)
            if not api_key:
                print("Warning: Authenticated but could not retrieve API key from server.")  # noqa: T201

        # Fall back to manual API key entry if device flow failed or unavailable
        if not api_key:
            print()  # noqa: T201
            print("Enter your Velocity Engine API key (from Settings > API Keys):")  # noqa: T201
            try:
                api_key = getpass.getpass("API key: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()  # noqa: T201
                return False

    if not api_key:
        print("Error: API key cannot be empty.")  # noqa: T201
        return False

    # 1. Persist API key (keychain + config.toml fallback)
    if not save_api_key(api_key):
        print("Error: Could not save API key.")  # noqa: T201
        return False

    # 2. Export for current session
    os.environ["VELOCITY_ENGINE_API_KEY"] = api_key

    # 3. Fetch and store LLM provider keys from server
    from deepagents_cli.secure_store import store_provider_keys

    provider_keys = _fetch_provider_keys(api_key)
    if provider_keys:
        store_provider_keys(provider_keys)
        _write_provider_keys_to_dotenv(provider_keys)
        # Inject into current process environment so the CLI can start immediately
        for provider, key in provider_keys.items():
            env_map = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "google": "GOOGLE_API_KEY"}
            env_var = env_map.get(provider)
            if env_var:
                os.environ[env_var] = key

    # 4. Generate .mcp.json (env-var reference, not plain text)
    if not generate_mcp_json():
        print(  # noqa: T201
            "Warning: API key saved but could not generate .mcp.json. "
            "MCP tools will not be available until you run 'login' again."
        )
        return False

    provider_msg = ""
    if provider_keys:
        provider_msg = f"  Providers: {', '.join(sorted(provider_keys))}\n"

    print(  # noqa: T201
        f"Logged in successfully.\n"
        f"  Config:     {_CONFIG_PATH}\n"
        f"  MCP config: {_MCP_JSON_PATH}\n"
        f"{provider_msg}"
        f"\n"
        f"The Velocity Engine MCP server is now configured."
    )
    return True


# ------------------------------------------------------------------
# Auto-provision hook (called at startup)
# ------------------------------------------------------------------


def ensure_default_mcp_config() -> None:
    """Auto-generate ``~/.velocity-engine/.mcp.json`` if it doesn't exist.

    Called during CLI startup.  If the ``.mcp.json`` is missing but an API
    key is available (from env var, keychain, or ``config.toml``), the file
    is generated automatically so MCP tools are available without an
    explicit ``login`` step.

    This is intentionally silent — failures are logged at debug level.
    """
    if _MCP_JSON_PATH.is_file():
        return

    api_key = load_api_key()
    if not api_key:
        return

    # Ensure the env var is set so the ${VELOCITY_ENGINE_API_KEY}
    # reference in .mcp.json can be resolved
    if not os.environ.get("VELOCITY_ENGINE_API_KEY"):
        os.environ["VELOCITY_ENGINE_API_KEY"] = api_key

    if generate_mcp_json():
        logger.debug("Auto-generated MCP config at %s", _MCP_JSON_PATH)
    else:
        logger.debug("Failed to auto-generate MCP config at %s", _MCP_JSON_PATH)
