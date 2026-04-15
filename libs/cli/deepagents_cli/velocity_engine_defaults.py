"""Velocity Engine default configuration for Design-Bot MCP integration.

Provides the default MCP server config that connects the CLI to the
Design-Bot platform API. The ``VELOCITY_ENGINE_API_KEY`` environment
variable (or ``~/.velocity-engine/config.toml`` ``[auth].api_key``) must
be set for the connection to authenticate.
"""

from __future__ import annotations

DEFAULT_MCP_CONFIG = {
    "mcpServers": {
        "design-bot": {
            "type": "http",
            "url": "https://agentic.precision.ai/api/v1/mcp",
            "headers": {
                "Authorization": "Bearer ${VELOCITY_ENGINE_API_KEY}",
            },
        }
    }
}
"""Template MCP config.

The ``${VELOCITY_ENGINE_API_KEY}`` env-var reference is expanded at
connection time by the MCP client.  The actual key is stored securely
in the OS keychain via ``keyring`` and injected into the environment
at CLI startup.
"""

DEFAULT_SERVER_URL = "https://agentic.precision.ai"
"""Base URL of the Design-Bot platform."""
