"""Keycloak Device Authorization Grant flow for CLI login.

Implements `RFC 8628`_ (OAuth 2.0 Device Authorization Grant) against a
Keycloak server.  Uses only ``urllib.request`` from the standard library to
avoid adding HTTP-client dependencies.

.. _RFC 8628: https://datatracker.ietf.org/doc/html/rfc8628
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)

DEFAULT_KEYCLOAK_URL = "https://auth.precision.ai"
"""Base URL of the Keycloak server (no trailing slash)."""

DEFAULT_REALM = "precisionai"
"""Keycloak realm that hosts the Velocity Engine client."""

DEFAULT_CLIENT_ID = "velocity-engine-cli"
"""Public OAuth 2.0 client ID registered for the CLI."""


def device_flow_login(
    keycloak_url: str = DEFAULT_KEYCLOAK_URL,
    realm: str = DEFAULT_REALM,
    client_id: str = DEFAULT_CLIENT_ID,
) -> dict | None:
    """Execute the OAuth 2.0 Device Authorization Grant.

    1. ``POST`` to device-auth endpoint to get *device_code* + *user_code*.
    2. Display the verification URI and user code to the operator.
    3. Poll the token endpoint until the browser auth is completed.

    Args:
        keycloak_url: Base URL of the Keycloak instance.
        realm: Keycloak realm name.
        client_id: Public OAuth 2.0 client ID.

    Returns:
        Token dict with ``access_token``, ``refresh_token``, etc., or
        ``None`` on failure / timeout.
    """
    device_endpoint = (
        f"{keycloak_url}/realms/{realm}/protocol/openid-connect/auth/device"
    )
    token_endpoint = (
        f"{keycloak_url}/realms/{realm}/protocol/openid-connect/token"
    )

    # ------------------------------------------------------------------
    # Step 1 — Request device code
    # ------------------------------------------------------------------
    data = urllib.parse.urlencode({
        "client_id": client_id,
        "scope": "openid profile email",
    }).encode()

    try:
        req = urllib.request.Request(device_endpoint, data=data)
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            device_data: dict = json.loads(resp.read())
    except Exception:  # noqa: BLE001
        logger.debug("Device flow endpoint unreachable", exc_info=True)
        print("Could not reach authentication server. Falling back to API key entry.")  # noqa: T201
        return None

    device_code: str = device_data["device_code"]
    user_code: str = device_data["user_code"]
    verification_uri: str = (
        device_data.get("verification_uri_complete")
        or device_data["verification_uri"]
    )
    interval: int = device_data.get("interval", 5)
    expires_in: int = device_data.get("expires_in", 600)

    # ------------------------------------------------------------------
    # Step 2 — Display the code to the user
    # ------------------------------------------------------------------
    print(  # noqa: T201
        f"\nTo authenticate, open this URL in your browser:\n"
        f"\n"
        f"  {verification_uri}\n"
        f"\n"
        f"  Code: {user_code}\n"
        f"\n"
        f"Waiting for authentication...",
    )

    # Best-effort auto-open in default browser
    try:
        import webbrowser

        webbrowser.open(verification_uri)
    except Exception:  # noqa: BLE001
        pass

    # ------------------------------------------------------------------
    # Step 3 — Poll for token
    # ------------------------------------------------------------------
    deadline = time.monotonic() + expires_in

    while time.monotonic() < deadline:
        time.sleep(interval)

        poll_data = urllib.parse.urlencode({
            "client_id": client_id,
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": device_code,
        }).encode()

        try:
            poll_req = urllib.request.Request(token_endpoint, data=poll_data)
            with urllib.request.urlopen(poll_req, timeout=30) as resp:  # noqa: S310
                token_data: dict = json.loads(resp.read())
                print("Authenticated successfully!")  # noqa: T201
                return token_data
        except urllib.error.HTTPError as exc:
            try:
                error_body: dict = json.loads(exc.read())
            except Exception:  # noqa: BLE001
                logger.error("Unreadable error response during token polling")
                return None

            error = error_body.get("error", "")

            if error == "authorization_pending":
                continue
            if error == "slow_down":
                interval += 1
                continue
            if error == "expired_token":
                print("Authentication timed out. Please try again.")  # noqa: T201
                return None
            if error == "access_denied":
                print("Authentication was denied.")  # noqa: T201
                return None

            logger.error("Token polling error: %s", error_body)
            return None
        except Exception:  # noqa: BLE001
            logger.error("Token polling failed", exc_info=True)
            return None

    print("Authentication timed out.")  # noqa: T201
    return None
