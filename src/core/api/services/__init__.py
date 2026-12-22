"""``ApiService``: comment-preserving read/write access to ``config/config.yaml``."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ruamel.yaml.comments import CommentedMap

import core.degraded
import core.error_codes
import core.paths
from core import config_schema
from core.config_lock import config_transaction
from core.utils import normalize_config_version
from core.validation_framework import validate_config_schema
from core.version import EXPECTED_CONFIG_VERSION
from core.yaml_utils import deep_update_rt, load_yaml

log = logging.getLogger(__name__)

# Placeholder returned by ``GET /config`` instead of real secret values.
# ``write_config`` strips it again, so a GUI round-trip (read → edit →
# write) never overwrites a stored secret with the placeholder.
REDACTED_PLACEHOLDER = "__REDACTED__"

_SECRET_KEY_NAMES = frozenset(
    {"password", "secret", "token", "api_key", "github_token"}
)
# Full dotted paths declared ``secret: true`` in ``core.config_schema``.
_SCHEMA_SECRET_PATHS = frozenset(config_schema.get_secret_paths())

# URL-bearing config keys (outbound webhooks, callbacks, API endpoints).
# Their value is not a secret per se, but webhook URLs often embed a token
# in the userinfo, query string or path (Discord/Slack webhooks).
_URL_KEY_HINTS = ("url", "webhook", "callback", "endpoint")
_URL_SECRET_QUERY_KEYS = frozenset(
    {
        "token",
        "key",
        "secret",
        "api_key",
        "apikey",
        "access_token",
        "auth",
        "signature",
        "sig",
        "password",
    }
)


def _is_secret_key(key: Any) -> bool:
    """Return whether a config key holds a secret value.

    Matching is case-insensitive and exact against the known secret key names;
    nested keys are classified by their own name, not their parent path."""

    return str(key).lower() in _SECRET_KEY_NAMES


def _is_url_key(key: Any) -> bool:
    """Return whether a key likely holds a URL that may embed credentials."""
    lowered = str(key).lower()
    return any(hint in lowered for hint in _URL_KEY_HINTS)


def _is_redactable_key(key: Any) -> bool:
    """Return whether a value under *key* may be replaced by the placeholder."""
    return _is_secret_key(key) or _is_url_key(key)


def _redact_url(value: str) -> str:
    """Mask credentials embedded in a URL (userinfo, query, webhook token).

    Plain URLs are returned unchanged so the config editor keeps useful
    values.  The function is deliberately conservative: it only rewrites the
    parts that are known credential carriers.
    """
    try:
        parts = urlsplit(value)
    except ValueError:
        return value
    if not parts.scheme or not parts.netloc:
        return value

    netloc = parts.netloc
    if "@" in netloc:
        netloc = f"{REDACTED_PLACEHOLDER}@{netloc.rsplit('@', 1)[1]}"

    query_pairs = parse_qsl(parts.query, keep_blank_values=True)
    redacted_query = [
        (
            key,
            REDACTED_PLACEHOLDER
            if key.lower() in _URL_SECRET_QUERY_KEYS and val
            else val,
        )
        for key, val in query_pairs
    ]
    query_changed = redacted_query != query_pairs

    segments = parts.path.split("/")
    path_changed = False
    for index, segment in enumerate(segments):
        lowered = segment.lower()
        if lowered in {"webhooks", "services"} and index + 1 < len(segments):
            # Discord: /api/webhooks/<id>/<token> — the id identifies the
            # webhook and is not a credential, so only the token is masked.
            # Slack: /services/T/B/X — every following segment is secret.
            start = index + 2 if lowered == "webhooks" else index + 1
            for follow in range(start, len(segments)):
                if segments[follow]:
                    segments[follow] = REDACTED_PLACEHOLDER
                    path_changed = True
            break

    if netloc == parts.netloc and not query_changed and not path_changed:
        return value

    return urlunsplit(
        (
            parts.scheme,
            netloc,
            "/".join(segments) if path_changed else parts.path,
            urlencode(redacted_query) if query_changed else parts.query,
            parts.fragment,
        )
    )


def _redact(value: Any, key: Any = None, path: str = "") -> Any:
    """Deep-copy *value*, replacing secret strings with the placeholder.

    Secret paths declared in :mod:`core.config_schema` are masked by their
    full dotted path; the name-based check remains as a fallback for unknown
    keys.  URL-bearing keys are passed through :func:`_redact_url` instead of
    being fully masked, so credentials embedded in webhook URLs are hidden
    while the rest of the URL stays editable.
    """
    if isinstance(value, dict):
        result: dict[Any, Any] = {}
        for item_key, item_val in value.items():
            item_path = f"{path}.{item_key}" if path else str(item_key)
            if (
                (item_path in _SCHEMA_SECRET_PATHS or _is_secret_key(item_key))
                and isinstance(item_val, str)
                and item_val
            ):
                result[item_key] = REDACTED_PLACEHOLDER
            else:
                result[item_key] = _redact(item_val, item_key, item_path)
        return result
    if isinstance(value, list):
        return [_redact(item, key, path) for item in value]
    if isinstance(value, str) and _is_url_key(key):
        return _redact_url(value)
    return value


def _strip_redacted(value: Any, key: Any = None) -> Any:
    """Remove placeholder leaves so config merges keep the stored secrets."""
    if isinstance(value, dict):
        return {
            item_key: _strip_redacted(item_val, item_key)
            for item_key, item_val in value.items()
            if not (_is_redactable_key(item_key) and item_val == REDACTED_PLACEHOLDER)
        }
    if isinstance(value, list):
        return [_strip_redacted(item, key) for item in value]
    return value


class ApiService:
    """Central business logic for the API server.

    Handles config read/write and uptime tracking.  Plugin registry
    access is now delegated entirely to ``PluginRegistry``.
    """

    def __init__(self) -> None:
        """Initialise uptime tracking and resolve the config file path.

        The normal location is ``config/config.yaml``. In development, when that
        file does not exist, ``defaults/config.yaml`` is used as a read fallback."""

        self._start_time: datetime = datetime.now(tz=UTC)

        # Config path with fallback:
        # 1. Standard location (used in builds):   root/config/config.yaml
        # 2. Fallback (dev mode):                   root/defaults/config.yaml
        self.config_path: Path = core.paths.get_config_file()
        if not self.config_path.exists():
            fallback = core.paths.get_root_dir() / "defaults" / "config.yaml"
            if fallback.exists():
                self.config_path = fallback
                # A silent fallback masks a broken install: surface it through
                # the crash manager / health monitor (event bus publish is
                # skipped in synchronous init context, which is fine — the
                # info stays available via diagnostics endpoints).
                core.degraded.report_degraded(
                    core.error_codes.CONFIG_0009,
                    "api_config",
                    "config.yaml not found — using defaults/config.yaml "
                    "fallback for the API service.",
                    path=str(fallback),
                    publish=False,
                )

    # ------------------------------------------------------------------
    # Uptime
    # ------------------------------------------------------------------

    def get_uptime(self) -> float:
        """Return the number of seconds since this service was created."""
        return (datetime.now(tz=UTC) - self._start_time).total_seconds()

    # ------------------------------------------------------------------
    # Config
    # ------------------------------------------------------------------

    def read_config(self) -> dict[str, Any]:
        """Load the YAML config file and normalise its version.

        If the user config exists but cannot be parsed (e.g. a YAML syntax
        error), the shipped ``defaults/config.yaml`` is served instead of
        raising — a broken config would otherwise turn every config-reading
        endpoint into an HTTP 500 and take the whole dashboard down. The
        fallback is surfaced as a degraded report (CONFIG-0002), which the
        dashboard shows in its degraded-mode banner.

        Raises:
            FileNotFoundError: neither the user config nor the defaults
                fallback exists.
        """
        if not self.config_path.exists():
            raise FileNotFoundError(f"Config file not found: {self.config_path}")
        try:
            data = load_yaml(self.config_path)
        except (OSError, ValueError) as exc:
            fallback = core.paths.get_root_dir() / "defaults" / "config.yaml"
            if not fallback.exists():
                raise
            core.degraded.report_degraded(
                core.error_codes.CONFIG_0002,
                "api_config",
                "config.yaml could not be parsed — serving "
                "defaults/config.yaml until it is fixed. "
                f"Parse error: {exc}",
                path=str(self.config_path),
            )
            data = load_yaml(fallback)

        # Normalise legacy integer / string config_version on load
        if "config_version" in data:
            try:
                data["config_version"] = normalize_config_version(
                    data["config_version"]
                )
            except ValueError:
                log.warning(
                    "Unrecognised config_version %r — treating as legacy",
                    data["config_version"],
                )
                data["config_version"] = "0.0"

        return data

    def write_config(
        self,
        data: dict[str, Any],
        backup: bool = True,
        replace_keys: list[str] | None = None,
    ) -> None:
        """Validate and write a config dict back to the YAML file atomically.

        Uses a cross-process file lock to prevent concurrent writes from
        corrupting the config.  The entire read-modify-write cycle runs
        inside the lock so that no changes are lost between reading the
        existing file and writing the merged result.

        The ``config_version`` is normalised and upgraded to the current
        baseline (*e.g.* legacy ``"0.7"`` → ``"1.0"``).

        If *backup* is ``True`` the previous file is copied to a versioned
        backup (``config.yaml.v1.bak``, ``config.yaml.v2.bak``, …).

        *replace_keys* allows callers to specify top-level keys whose nested
        dicts should be fully replaced rather than merged.  This ensures
        deleted sub-keys are removed on disk (``deep_update_rt`` preserves
        old keys by default to keep YAML comments).

        Values equal to :data:`REDACTED_PLACEHOLDER` are removed before
        merging, so clients that echo back a redacted ``GET /config``
        response never overwrite the real secrets on disk.

        In development the read fallback may point at
        ``defaults/config.yaml``. Writing then targets the real user config
        path instead, so the shipped template is never modified.
        """
        data = _strip_redacted(data)
        data["config_version"] = EXPECTED_CONFIG_VERSION

        write_target = self.config_path
        defaults_path = (
            core.paths.get_root_dir() / "defaults" / "config.yaml"
        ).resolve()
        if write_target.resolve() == defaults_path:
            # Reading falls back to the shipped template in dev mode; writing
            # must create the user's own config rather than edit that template.
            write_target = core.paths.get_config_file()
            write_target.parent.mkdir(parents=True, exist_ok=True)

        with config_transaction(write_target, backup=backup) as existing:
            # For keys marked as replace, remove nested keys in existing
            # that are not in data.
            if replace_keys:
                for key in replace_keys:
                    if key in data and key in existing:
                        old_val = existing[key]
                        new_val = data[key]
                        if isinstance(old_val, (CommentedMap, dict)) and isinstance(
                            new_val, dict
                        ):
                            for old_nested_key in list(old_val.keys()):
                                if (
                                    old_nested_key not in new_val
                                    # Redacted GET responses strip secret leaves;
                                    # deleting them here would erase the stored
                                    # password/token/webhook instead of preserving it.
                                    and not _is_redactable_key(old_nested_key)
                                ):
                                    del old_val[old_nested_key]

            deep_update_rt(existing, data)
            validate_config_schema(existing)

        # Keep subsequent reads/writes on the path we actually wrote.
        self.config_path = write_target
        log.info("Config written: %s", write_target)

    def get_config_status(self) -> bool:
        """Return whether the resolved config file currently exists."""
        return self.config_path.exists()

    def get_config_redacted(self) -> dict[str, Any]:
        """Read the config with secret values replaced by the placeholder."""
        return _redact(self.read_config())
