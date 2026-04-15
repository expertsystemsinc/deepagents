"""Secure credential storage using OS keychain via keyring.

Provides a thin wrapper around the ``keyring`` library for all credential
operations in the Velocity Engine CLI.  Falls back gracefully when the OS
keychain is unavailable (CI environments, containers, etc.).
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

SERVICE_NAME = "velocity-engine"
"""Keyring service name used as the namespace for all stored secrets."""

# ---------------------------------------------------------------------------
# Provider → environment variable mapping
# ---------------------------------------------------------------------------

_PROVIDER_ENV_MAP: dict[str, str] = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "google": "GOOGLE_API_KEY",
}
"""Maps provider short-names to the environment variables the deepagents SDK
expects.  Add new providers here as needed."""


# ---------------------------------------------------------------------------
# Low-level credential helpers
# ---------------------------------------------------------------------------


def store_credential(key: str, value: str) -> bool:
    """Store a credential in the OS keychain.

    Args:
        key: Credential name (e.g. ``'api-key'``, ``'anthropic-api-key'``).
        value: The secret value to store.

    Returns:
        ``True`` on success, ``False`` when the keychain is unavailable.
    """
    import keyring

    try:
        keyring.set_password(SERVICE_NAME, key, value)
    except Exception:  # noqa: BLE001
        logger.warning(
            "Failed to store credential '%s' in keychain, falling back to config file",
            key,
        )
        return False
    return True


def get_credential(key: str) -> str | None:
    """Retrieve a credential from the OS keychain.

    Args:
        key: Credential name previously stored via :func:`store_credential`.

    Returns:
        The secret string, or ``None`` when not found / keychain unavailable.
    """
    import keyring

    try:
        return keyring.get_password(SERVICE_NAME, key)
    except Exception:  # noqa: BLE001
        logger.debug("Failed to read credential '%s' from keychain", key)
        return None


def delete_credential(key: str) -> bool:
    """Delete a credential from the OS keychain.

    Args:
        key: Credential name to remove.

    Returns:
        ``True`` on success or if the credential did not exist.
    """
    import keyring
    from keyring.errors import PasswordDeleteError

    try:
        keyring.delete_password(SERVICE_NAME, key)
    except PasswordDeleteError:
        # Already absent — that's fine.
        return True
    except Exception:  # noqa: BLE001
        return False
    return True


# ---------------------------------------------------------------------------
# Higher-level helpers for LLM provider keys
# ---------------------------------------------------------------------------


def store_provider_keys(keys: dict[str, str]) -> None:
    """Store multiple LLM provider API keys.

    Args:
        keys: Dict of ``provider_name`` → ``api_key``
              (e.g. ``{'anthropic': 'sk-ant-...', 'openai': 'sk-...'}``).
    """
    for provider, api_key in keys.items():
        store_credential(f"{provider}-api-key", api_key)


def get_provider_key(provider: str) -> str | None:
    """Retrieve a single provider's API key from the keychain.

    Args:
        provider: Short provider name (e.g. ``'anthropic'``).
    """
    return get_credential(f"{provider}-api-key")


def inject_provider_keys_to_env() -> None:
    """Load stored provider keys and set as environment variables.

    This allows the deepagents SDK to pick them up naturally — it reads
    ``ANTHROPIC_API_KEY``, ``OPENAI_API_KEY``, etc. from the process
    environment.

    Only sets variables that are not already present so explicit env-var
    overrides are honoured.
    """
    for provider, env_var in _PROVIDER_ENV_MAP.items():
        if not os.environ.get(env_var):
            key = get_provider_key(provider)
            if key:
                os.environ[env_var] = key
                logger.debug("Injected %s from keychain", env_var)

    # Also inject the Velocity Engine API key itself
    if not os.environ.get("VELOCITY_ENGINE_API_KEY"):
        api_key = get_credential("api-key")
        if api_key:
            os.environ["VELOCITY_ENGINE_API_KEY"] = api_key
            logger.debug("Injected VELOCITY_ENGINE_API_KEY from keychain")


def delete_all_credentials() -> None:
    """Remove all Velocity Engine credentials from the OS keychain.

    Used by the ``logout`` command to wipe stored secrets.
    """
    # Core API key
    delete_credential("api-key")

    # Provider keys
    for provider in _PROVIDER_ENV_MAP:
        delete_credential(f"{provider}-api-key")
