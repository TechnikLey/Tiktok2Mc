"""Shared API key store — avoids circular imports between server.py and routes."""

_api_key: str = ""


def get_api_key() -> str:
    """Return the configured API key (empty string = auth disabled)."""
    return _api_key


def set_api_key(key: str | None) -> str:
    """Normalize and store the configured API key at startup.

    YAML can parse an unquoted numeric key as ``int``; coercing it to ``str``
    keeps :func:`secrets.compare_digest` from raising ``TypeError`` (HTTP 500)
    on remote requests and makes every auth check use the same value.

    Args:
        key: Configured key, or ``None``/empty for auth disabled.

    Returns:
        The normalized string key stored for the process.
    """
    global _api_key
    if key is None:
        _api_key = ""
    elif isinstance(key, str):
        _api_key = key
    else:
        _api_key = str(key)
    return _api_key
