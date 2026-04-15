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
    """Write ``~/.velocity-engine/.mcp.json`` using an env-var reference.

    The API key is **not** embedded in the file.  Instead the
    ``Authorization`` header references ``${VELOCITY_ENGINE_API_KEY}``
    which is set from the keychain at startup.

    Args:
        mcp_path: Override for the output path (used by tests).

    Returns:
        ``True`` on success.
    """
    from deepagents_cli.velocity_engine_defaults import DEFAULT_MCP_CONFIG

    if mcp_path is None:
        mcp_path = _MCP_JSON_PATH

    import copy

    config = copy.deepcopy(DEFAULT_MCP_CONFIG)
    # Replace the placeholder with an env-var reference — MCP clients
    # expand ``${VAR}`` at connection time.
    headers = config["mcpServers"]["design-bot"]["headers"]
    headers["Authorization"] = "Bearer ${VELOCITY_ENGINE_API_KEY}"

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

    Calls ``GET /api/v1/tool-credentials`` with the platform API key.

    Args:
        api_key: Velocity Engine API key.

    Returns:
        Dict of ``provider_name`` -> ``api_key`` (may be empty).
    """
    url = f"{_get_server_url()}/api/v1/tool-credentials"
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

    # Normalise server response into {provider: key} dict
    result: dict[str, str] = {}
    if isinstance(data, list):
        for item in data:
            provider = item.get("provider", "").lower()
            key = item.get("apiKey") or item.get("api_key") or item.get("key", "")
            if provider and key:
                result[provider] = key
    elif isinstance(data, dict):
        # Could be {provider: key} directly or nested
        for k, v in data.items():
            if isinstance(v, str) and v:
                result[k.lower()] = v
            elif isinstance(v, dict):
                key = v.get("apiKey") or v.get("api_key") or v.get("key", "")
                if key:
                    result[k.lower()] = key

    return result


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
    from deepagents_cli.secure_store import store_provider_keys

    if not api_key:
        # Attempt Keycloak device flow
        from deepagents_cli.keycloak_device_flow import device_flow_login

        token_data = device_flow_login()
        if not token_data:
            print("Login failed. You can also log in with: velocity-engine login --api-key <key>")  # noqa: T201
            return False

        access_token = token_data.get("access_token", "")

        # Exchange the access token for a platform API key
        api_key = _fetch_or_create_api_key(access_token)
        if not api_key:
            print("Error: Could not retrieve API key from the server.")  # noqa: T201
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
    provider_keys = _fetch_provider_keys(api_key)
    if provider_keys:
        store_provider_keys(provider_keys)
        providers = ", ".join(sorted(provider_keys))
        logger.debug("Stored provider keys: %s", providers)

    # 4. Generate .mcp.json (env-var reference, not plain text)
    if not generate_mcp_json():
        print(  # noqa: T201
            "Warning: API key saved but could not generate .mcp.json. "
            "MCP tools will not be available until you run 'login' again."
        )
        return False

    # 5. Inject provider keys into the current process
    from deepagents_cli.secure_store import inject_provider_keys_to_env

    inject_provider_keys_to_env()

    provider_msg = ""
    if provider_keys:
        provider_msg = f"  Providers: {', '.join(sorted(provider_keys))}\n"

    print(  # noqa: T201
        f"Logged in successfully.\n"
        f"  Config:     {_CONFIG_PATH}\n"
        f"  MCP config: {_MCP_JSON_PATH}\n"
        f"{provider_msg}"
        f"\n"
        f"The Velocity Engine MCP server is now configured.\n"
        f"Restart the CLI to connect to MCP tools."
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
