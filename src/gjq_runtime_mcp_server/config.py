"""Configuration, credential masking, and safety guard settings.

Centralizes environment variable parsing and account persistence helpers for
the GJQ Runtime MCP server targeting ``gjq-client >= 0.2.4``.
"""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, Iterator

from gjq_client.local.client import LOCAL_ENGINES

ACCOUNT_CONFIG_FILE = Path.home() / ".gjq_client" / "gjq_client_account.json"
API_KEY_URL = "https://www.tiangongqs.com/cloud/circuit"
VALID_CLOUD_CHANNELS = frozenset({"gjq_cloud"})

DEFAULT_MAX_SHOTS = 100_000
DEFAULT_CLOUD_SUBMISSION_LIMIT = 20
DEFAULT_MAX_WAIT_SECONDS = 300.0
DEFAULT_LOCAL_ENGINE = "auto"

_sdk_config_path_lock = threading.Lock()


class GuardError(Exception):
    """Raised when an MCP-level safety guard or usage constraint rejects a call."""


def _parse_positive_int(raw: str | None) -> int | None:
    if not raw or not raw.strip():
        return None
    try:
        value = int(raw.strip())
    except ValueError:
        return None
    return value if value > 0 else None


def _env_positive_int(name: str, default: int) -> int:
    value = _parse_positive_int(os.environ.get(name))
    return value if value is not None else default


def _env_positive_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        return default
    return value if value > 0 else default


def max_shots() -> int:
    return _env_positive_int("GJQ_MAX_SHOTS", DEFAULT_MAX_SHOTS)


def cloud_submission_limit() -> int:
    """Read cloud submission limit per server process.

    Prefers ``GJQ_MAX_CLOUD_SUBMISSIONS`` and falls back to the legacy
    ``GJQ_MAX_SUBMISSIONS_PER_SESSION`` variable for backward compatibility.
    """
    primary = _parse_positive_int(os.environ.get("GJQ_MAX_CLOUD_SUBMISSIONS"))
    if primary is not None:
        return primary
    legacy = _parse_positive_int(os.environ.get("GJQ_MAX_SUBMISSIONS_PER_SESSION"))
    if legacy is not None:
        return legacy
    return DEFAULT_CLOUD_SUBMISSION_LIMIT


def max_wait_seconds() -> float:
    return _env_positive_float("GJQ_MAX_WAIT_SECONDS", DEFAULT_MAX_WAIT_SECONDS)


def default_local_engine() -> str:
    raw = (os.environ.get("GJQ_LOCAL_ENGINE") or DEFAULT_LOCAL_ENGINE).strip().lower()
    if raw in LOCAL_ENGINES:
        return raw
    return DEFAULT_LOCAL_ENGINE


def mask_api_key(api_key: str) -> str:
    """Mask an API key for safe display in tool responses."""
    cleaned = api_key.strip()
    if len(cleaned) <= 6:
        return "***"
    return f"{cleaned[:4]}***{cleaned[-2:]}"


def read_account_file(path: Path | None = None) -> tuple[dict[str, Any] | None, str | None]:
    """Read and validate the cached ``gjq-client`` account JSON file."""
    target = path or ACCOUNT_CONFIG_FILE
    if not target.exists():
        return None, None
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"Failed to read GJQ account config: {exc}"
    if not isinstance(raw, dict):
        return None, "Account config file must contain a JSON object."
    return raw, None


@contextmanager
def sdk_account_config_path(path: Path | None) -> Iterator[None]:
    """Temporarily point ``gjq-client`` at a specific or ephemeral account file.

    When ``path`` is ``None``, a fresh temporary directory is created and removed
    immediately on exit so env-provided or ``persist=False`` credentials are
    never persisted to the user's home directory or left behind in temp storage.
    """
    import gjq_client.gjq_runtime.gjq_runtime_service as sdk_runtime_service

    with _sdk_config_path_lock:
        original = sdk_runtime_service._DEFAULT_ACCOUNT_CONFIG_JSON_FILE
        if path is not None:
            sdk_runtime_service._DEFAULT_ACCOUNT_CONFIG_JSON_FILE = str(path)
            try:
                yield
            finally:
                sdk_runtime_service._DEFAULT_ACCOUNT_CONFIG_JSON_FILE = original
        else:
            with tempfile.TemporaryDirectory(prefix="gjq-runtime-mcp-") as tmp_dir:
                ephemeral = Path(tmp_dir) / "gjq_client_account.json"
                sdk_runtime_service._DEFAULT_ACCOUNT_CONFIG_JSON_FILE = str(ephemeral)
                try:
                    yield
                finally:
                    sdk_runtime_service._DEFAULT_ACCOUNT_CONFIG_JSON_FILE = original
