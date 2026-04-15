"""Version information and lightweight constants for `velocity-engine-cli`."""

__version__ = "0.1.0"

DOCS_URL = "https://docs.precision.ai/velocity-engine/cli"
"""URL for `velocity-engine-cli` documentation."""

PYPI_URL = "https://pypi.org/pypi/velocity-engine-cli/json"
"""PyPI JSON API endpoint for version checks."""

CHANGELOG_URL = (
    "https://github.com/AIPrecisionAI/velocity-engine-cli/blob/velocity-engine/libs/cli/CHANGELOG.md"
)
"""URL for the full changelog."""

USER_AGENT = f"velocity-engine-cli/{__version__} update-check"
"""User-Agent header sent with PyPI requests."""
