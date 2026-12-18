"""Synchronous facade over ``gjq-client 0.2.4`` for the GJQ Runtime MCP server.

All public MCP concepts are exposed using ``job`` terminology (mapping directly
to the SDK's ``RuntimeJob`` and the cloud platform's ``instanceId`` primary key).
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime
import io
import os
import re
import sys
import threading
import time
from typing import Any, Iterator, Literal
import warnings

from gjq_client import (
    Estimator,
    GJQRuntimeService,
    Sampler,
    Session,
    generate_preset_pass_manager,
)
from gjq_client.client.runtime import RuntimeClient
from gjq_client.gjq_runtime.runtime_job import API_TO_JOB_STATUS
from gjq_client.local.client import LOCAL_BACKEND_NAME, aer_available
from gjq_client.utils.exceptions import (
    RuntimeJobFailureError,
    RuntimeJobTimeoutError,
)
from qiskit import QuantumCircuit, qasm2

from . import circuits, config, recommend
from .config import API_KEY_URL, GuardError
from .store import RuntimeStore, TrackedJob, TrackedSession

TERMINAL_JOB_STATUSES = frozenset({"DONE", "ERROR", "CANCELLED"})
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_POLL_INITIAL_INTERVAL = 0.2
_POLL_BACKOFF_FACTOR = 2.0
_POLL_MAX_INTERVAL = 2.0

_UNCONFIGURED_NEXT_STEP = (
    "Obtain an API key from api_key_url and set GJQ_API_KEY or call "
    "configure_account, or run offline with backend_name='FAS-LOCAL'."
)

_service: GJQRuntimeService | None = None
_active_account: dict[str, Any] | None = None
_service_lock = threading.Lock()

store = RuntimeStore()


# ==========================================================================
# Thread-safe stdout suppression & warning capture
# ==========================================================================

_stdout_lock = threading.Lock()
_stdout_refcount = 0
_original_stdout: Any = None
_thread_stdout = threading.local()


class _ThreadScopedStdout:
    """Routes stdout writes to a thread-local sink only for opted-in threads."""

    def __init__(self, wrapped: Any) -> None:
        self._wrapped = wrapped

    def _target(self) -> Any:
        sink = getattr(_thread_stdout, "sink", None)
        return sink if sink is not None else self._wrapped

    def write(self, data: str) -> int:
        return self._target().write(data)

    def flush(self) -> None:
        self._target().flush()

    def isatty(self) -> bool:
        return bool(self._target().isatty())

    def __getattr__(self, name: str) -> Any:
        return getattr(self._wrapped, name)


@contextmanager
def capture_sdk_io() -> Iterator[list[str]]:
    """Suppress thread-local SDK ``print()`` output and capture ``warnings``."""
    global _stdout_refcount, _original_stdout

    captured_warnings: list[str] = []
    with _stdout_lock:
        if _stdout_refcount == 0:
            _original_stdout = sys.stdout
            sys.stdout = _ThreadScopedStdout(_original_stdout)  # type: ignore[assignment]
        _stdout_refcount += 1

    prev_sink = getattr(_thread_stdout, "sink", None)
    _thread_stdout.sink = io.StringIO()
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            yield captured_warnings
            for item in caught:
                message = str(item.message).strip()
                if message and message not in captured_warnings:
                    captured_warnings.append(message)
    finally:
        _thread_stdout.sink = prev_sink
        with _stdout_lock:
            _stdout_refcount -= 1
            if _stdout_refcount == 0 and _original_stdout is not None:
                sys.stdout = _original_stdout
                _original_stdout = None


# ==========================================================================
# Serialization & internal extraction helpers
# ==========================================================================


def to_jsonable(value: Any) -> Any:
    """Recursively normalize SDK / Qiskit / NumPy values into JSON-safe types."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, complex):
        return value.real if value.imag == 0 else {"real": value.real, "imag": value.imag}
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_jsonable(v) for v in value]
    if hasattr(value, "tolist") and callable(value.tolist):
        return to_jsonable(value.tolist())
    if hasattr(value, "item") and callable(value.item):
        return to_jsonable(value.item())
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return to_jsonable(value.to_dict())
    return str(value)


def _normalize_job_status(raw_state: Any) -> str | None:
    if raw_state is None:
        return None
    text = str(raw_state).strip()
    if not text:
        return None
    mapped = API_TO_JOB_STATUS.get(text) or API_TO_JOB_STATUS.get(text.lower())
    return mapped or text.upper()


def _extract_job_id(job: Any) -> str:
    """Read the job ID from a ``RuntimeJob`` (supports future public ``job_id``)."""
    raw = getattr(job, "job_id", None)
    if callable(raw):
        raw = raw()
    if raw is None:
        raw = getattr(job, "_job_id", None)
    if isinstance(raw, (list, tuple)):
        if len(raw) != 1:
            raise GuardError(
                f"Expected a single job id, got {len(raw)}; batch submission "
                "is not supported by this tool."
            )
        raw = raw[0]
    if raw is None or not str(raw).strip():
        raise GuardError("The submitted job did not return a valid job id.")
    return str(raw)


def _available_cloud_backends(service: GJQRuntimeService) -> list[dict[str, Any]]:
    """Fetch cloud backend summaries without emitting CLI tables to stdout."""
    available_fn = getattr(service, "_available_backends", None)
    if callable(available_fn):
        return list(available_fn())
    with capture_sdk_io():
        return list(service.list_backends())


def _extract_session_status(details: dict[str, Any]) -> str | None:
    session_info = details.get("sessionInfo")
    if isinstance(session_info, dict) and session_info.get("status") is not None:
        return str(session_info["status"])
    status = details.get("status")
    return str(status) if status is not None else None


def _extract_failure_summary(log_text: Any, max_chars: int = 300) -> str | None:
    if not isinstance(log_text, str):
        return None
    lines = [line.strip() for line in log_text.splitlines() if line.strip()]
    if not lines:
        return None
    markers = ("Error:", "Exception:", "FAILED", "失败", "错误")
    for line in reversed(lines):
        if any(marker in line for marker in markers):
            summary = line
            break
    else:
        summary = " | ".join(lines[-2:])
    if len(summary) > max_chars:
        return summary[: max_chars - 3] + "..."
    return summary


# ==========================================================================
# Account & service lifecycle
# ==========================================================================


def reset_runtime_state() -> None:
    """Clear cached service, active account metadata, and in-memory stores."""
    global _service, _active_account
    with _service_lock:
        _service = None
        _active_account = None
    store.reset()


def _build_configured_account(
    *,
    source: str,
    channel: str,
    api_key: str,
    base_url: str | None,
    backend_url: str | None,
    persisted: bool,
) -> dict[str, Any]:
    return {
        "configured": True,
        "source": source,
        "channel": channel,
        "api_key": config.mask_api_key(api_key),
        "base_url": base_url,
        "backend_url": backend_url,
        "persisted": persisted,
        "api_key_url": API_KEY_URL,
    }


def _build_unconfigured_account(error: str | None = None) -> dict[str, Any]:
    info: dict[str, Any] = {
        "configured": False,
        "api_key_url": API_KEY_URL,
        "next_step": _UNCONFIGURED_NEXT_STEP,
    }
    if error is not None:
        info["error"] = error
    return info


def _validate_identifier(value: Any, name: str) -> str:
    """Reject empty strings and URL path/query/traversal characters for REST path segments."""
    if not isinstance(value, str) or not value.strip():
        raise GuardError(f"{name} must be a non-empty string.")
    cleaned = value.strip(" ")
    if ".." in cleaned or not _SAFE_ID_RE.fullmatch(cleaned):
        raise GuardError(
            f"Invalid {name} {cleaned!r}; only letters, digits, '.', '_', and '-' are allowed."
        )
    return cleaned


def configure_account(
    api_key: str,
    channel: str = "gjq_cloud",
    persist: bool = True,
) -> dict[str, Any]:
    """Authenticate and cache a ``GJQRuntimeService`` with explicit credentials.

    Endpoint overrides are read exclusively from trusted environment variables
    (``GJQ_BASE_URL`` / ``GJQ_BACKEND_URL``), never from tool arguments.
    """
    global _service, _active_account

    if channel not in config.VALID_CLOUD_CHANNELS:
        raise GuardError(
            f"Invalid cloud channel {channel!r}. Supported cloud channel: 'gjq_cloud'. "
            "(Use backend_name='FAS-LOCAL' for offline local simulation.)"
        )
    if not isinstance(api_key, str) or not api_key.strip():
        raise GuardError("api_key must be a non-empty string.")

    cleaned_key = api_key.strip()
    cleaned_base = (os.environ.get("GJQ_BASE_URL") or "").strip() or None
    cleaned_backend = (os.environ.get("GJQ_BACKEND_URL") or "").strip() or None

    target_path = config.ACCOUNT_CONFIG_FILE if persist else None
    with _service_lock:
        with capture_sdk_io(), config.sdk_account_config_path(target_path):
            service = GJQRuntimeService(
                channel=channel,
                api_key=cleaned_key,
                base_url=cleaned_base,
                backend_url=cleaned_backend,
            )
        _service = service
        _active_account = _build_configured_account(
            source="tool" if persist else "memory",
            channel=channel,
            api_key=cleaned_key,
            base_url=cleaned_base,
            backend_url=cleaned_backend,
            persisted=persist,
        )
        return dict(_active_account)


def get_service() -> GJQRuntimeService:
    """Return the cached cloud ``GJQRuntimeService``, initializing lazily if needed."""
    global _service, _active_account

    if _service is not None:
        return _service

    with _service_lock:
        if _service is not None:
            return _service

        api_key = (os.environ.get("GJQ_API_KEY") or "").strip()
        channel = (os.environ.get("GJQ_CHANNEL") or "gjq_cloud").strip()
        base_url = (os.environ.get("GJQ_BASE_URL") or "").strip() or None
        backend_url = (os.environ.get("GJQ_BACKEND_URL") or "").strip() or None

        if channel not in config.VALID_CLOUD_CHANNELS:
            raise GuardError(
                f"Invalid GJQ_CHANNEL={channel!r}. Supported value: 'gjq_cloud'. "
                "For offline local simulation, use backend_name='FAS-LOCAL'."
            )

        if api_key:
            with capture_sdk_io(), config.sdk_account_config_path(None):
                service = GJQRuntimeService(
                    channel=channel,
                    api_key=api_key,
                    base_url=base_url,
                    backend_url=backend_url,
                )
            _service = service
            _active_account = _build_configured_account(
                source="env",
                channel=channel,
                api_key=api_key,
                base_url=base_url,
                backend_url=backend_url,
                persisted=False,
            )
            return _service

        data, err = config.read_account_file()
        if err is not None:
            raise GuardError(err)
        if data is None:
            raise GuardError(
                f"No GJQ cloud account configured. Obtain an API key at {API_KEY_URL} "
                "and set GJQ_API_KEY or call configure_account first. "
                "(Tip: backend_name='FAS-LOCAL' works completely offline without an API key.)"
            )

        with capture_sdk_io(), config.sdk_account_config_path(config.ACCOUNT_CONFIG_FILE):
            service = GJQRuntimeService(
                channel=channel,
                base_url=base_url,
                backend_url=backend_url,
            )
        _service = service
        _active_account = _build_configured_account(
            source="file",
            channel=channel or data.get("channel") or "gjq_cloud",
            api_key=str(data.get("api_key") or ""),
            base_url=base_url or data.get("base_url"),
            backend_url=backend_url or data.get("backend_url"),
            persisted=True,
        )
        return _service


def is_cloud_configured() -> bool:
    """Return True if cloud credentials are active in memory, env, or config file."""
    if _service is not None or _active_account is not None:
        return True
    if (os.environ.get("GJQ_API_KEY") or "").strip():
        return True
    data, err = config.read_account_file()
    return err is None and data is not None and bool(data.get("api_key"))


def active_account_info() -> dict[str, Any]:
    """Return active cloud account summary (API key masked)."""
    if _active_account is not None:
        return dict(_active_account)

    env_key = (os.environ.get("GJQ_API_KEY") or "").strip()
    if env_key:
        return _build_configured_account(
            source="env",
            channel=(os.environ.get("GJQ_CHANNEL") or "gjq_cloud").strip(),
            api_key=env_key,
            base_url=(os.environ.get("GJQ_BASE_URL") or "").strip() or None,
            backend_url=(os.environ.get("GJQ_BACKEND_URL") or "").strip() or None,
            persisted=False,
        )

    data, err = config.read_account_file()
    if err is not None:
        return _build_unconfigured_account(error=err)
    if data is None:
        return _build_unconfigured_account()

    file_key = str(data.get("api_key") or "")
    if not file_key.strip():
        return _build_unconfigured_account(error="Account config file is missing api_key.")
    return _build_configured_account(
        source="file",
        channel=(os.environ.get("GJQ_CHANNEL") or data.get("channel") or "gjq_cloud").strip(),
        api_key=file_key,
        base_url=(os.environ.get("GJQ_BASE_URL") or "").strip() or data.get("base_url"),
        backend_url=(os.environ.get("GJQ_BACKEND_URL") or "").strip() or data.get("backend_url"),
        persisted=True,
    )


def local_simulator_info() -> dict[str, Any]:
    """Return offline ``FAS-LOCAL`` capability information."""
    return {
        "available": True,
        "backend_name": LOCAL_BACKEND_NAME,
        "default_engine": config.default_local_engine(),
        "aer_available": aer_available(),
    }


def cloud_quota_info() -> dict[str, Any]:
    """Return MCP-enforced cloud safety limits and current usage."""
    return {
        "max_shots": config.max_shots(),
        "cloud_submission_limit": config.cloud_submission_limit(),
        "cloud_submissions_used": store.cloud_submission_count(),
        "max_wait_seconds": config.max_wait_seconds(),
    }


# ==========================================================================
# Backends & transpilation
# ==========================================================================


def _is_local_backend_name(backend_name: str) -> bool:
    return backend_name.strip().upper() == LOCAL_BACKEND_NAME


def _resolve_backend(
    backend_name: str,
    *,
    local_engine: str | None = None,
) -> tuple[Any, bool, str | None]:
    cleaned = _validate_identifier(backend_name, "backend_name")
    if _is_local_backend_name(cleaned):
        engine = (local_engine or config.default_local_engine()).strip().lower()
        return store.get_local_backend(engine), True, engine

    if local_engine is not None:
        raise GuardError("local_engine is only supported for backend_name='FAS-LOCAL'.")
    service = get_service()
    with capture_sdk_io():
        backend = service.backend(cleaned)
    return backend, False, None


def _local_backend_summary() -> dict[str, Any]:
    return {
        "name": LOCAL_BACKEND_NAME,
        "type": "Local CPU Simulator",
        "max_qubits": 20,
        "available_qubits": 20,
        "pending_jobs": 0,
        "job_mode": ["job"],
        "is_local": True,
        "is_simulator": True,
        "default_engine": config.default_local_engine(),
        "aer_available": aer_available(),
    }


def list_backends(
    include_local: bool = True,
    *,
    min_qubits: int | None = None,
    simulator: bool | None = None,
    session_capable: bool | None = None,
    least_busy_first: bool = False,
) -> dict[str, Any]:
    """List available backends with optional filtering and queue-depth sorting."""
    if min_qubits is not None and (type(min_qubits) is not int or min_qubits < 1):
        raise GuardError("min_qubits must be a positive integer.")

    candidates: list[dict[str, Any]] = []
    if include_local:
        candidates.append(_local_backend_summary())

    cloud_configured = is_cloud_configured()
    if cloud_configured:
        service = get_service()
        for item in _available_cloud_backends(service):
            entry = to_jsonable(dict(item))
            pending = entry.get("num_of_pending_tasks", 0)
            entry["pending_jobs"] = int(pending) if isinstance(pending, int) and pending >= 0 else 0
            entry["is_local"] = False
            entry["is_simulator"] = RuntimeClient._is_simulator_backend(entry)
            candidates.append(entry)
    elif not include_local:
        get_service()

    filtered: list[dict[str, Any]] = []
    for entry in candidates:
        qubits = entry.get("available_qubits") or entry.get("max_qubits") or 0
        if min_qubits is not None and qubits < min_qubits:
            continue
        if simulator is not None and entry["is_simulator"] != simulator:
            continue
        modes = entry.get("job_mode") or []
        if session_capable is not None and ("session" in modes) != session_capable:
            continue
        filtered.append(entry)

    if least_busy_first:
        filtered.sort(key=lambda item: (item["pending_jobs"], str(item.get("name", ""))))

    response: dict[str, Any] = {
        "total": len(filtered),
        "cloud_configured": cloud_configured,
        "backends": filtered,
    }
    if not cloud_configured:
        response["note"] = (
            "Cloud account is not configured; only offline FAS-LOCAL is available. "
            "Set GJQ_API_KEY or call configure_account to include cloud backends."
        )
    return response


def backend_info(
    backend_name: str,
    *,
    include_properties: bool = False,
    refresh_properties: bool = False,
    local_engine: str | None = None,
) -> dict[str, Any]:
    """Return status, static configuration, and optional calibration properties."""
    backend, is_local, engine = _resolve_backend(backend_name, local_engine=local_engine)
    with capture_sdk_io():
        status_dict = to_jsonable(backend.status().to_dict())
        config_dict = to_jsonable(backend.configuration().to_dict())
        props_dict = None
        if include_properties:
            props = backend.properties(refresh=refresh_properties)
            props_dict = to_jsonable(props.to_dict()) if props is not None else None

    result: dict[str, Any] = {
        "backend_name": backend.name,
        "is_local": is_local,
        "backend_status": status_dict,
        "configuration": config_dict,
    }
    if engine is not None:
        result["local_engine"] = engine
    if include_properties:
        result["properties"] = props_dict
    return result


def recommend_backend(
    qasm2_source: str,
    *,
    primitive: Literal["sampler", "estimator"] = "sampler",
    observable: str | list[Any] | None = None,
    shots: int | None = None,
    goal: Literal["auto", "fast", "exact", "hardware", "offline"] = "auto",
    require_session: bool = False,
    amplitude_index: list[int] | None = None,
) -> dict[str, Any]:
    """Recommend suitable backends for an OpenQASM 2.0 circuit without submitting a job."""
    if primitive not in recommend.VALID_PRIMITIVES:
        raise GuardError(
            f"不支持的 primitive={primitive!r}，仅允许 'sampler' 或 'estimator'。"
            f"Invalid primitive {primitive!r}; must be 'sampler' or 'estimator'."
        )
    if goal not in recommend.VALID_GOALS:
        allowed = sorted(recommend.VALID_GOALS)
        raise GuardError(
            f"不支持的 goal={goal!r}，仅允许 {allowed}。"
            f"Invalid goal {goal!r}; must be one of {allowed}."
        )
    if shots is not None:
        if type(shots) is not int or shots < 0:
            raise GuardError(
                f"shots={shots!r} 无效，必须为非负整数（仅 MPS estimator 允许 0）。"
                f"Invalid shots {shots!r}; must be a non-negative integer (0 is only valid for MPS estimator)."
            )
        limit = config.max_shots()
        if shots > limit:
            raise GuardError(
                f"shots={shots} 超过当前服务上限 GJQ_MAX_SHOTS={limit}，请调小 shots 或提高环境变量 GJQ_MAX_SHOTS。"
                f"shots={shots} exceeds GJQ_MAX_SHOTS={limit}."
            )

    circuit = circuits.parse_qasm(qasm2_source)
    metrics = circuits.analyze_circuit(circuit)
    if metrics["unbound_parameters"]:
        params = metrics["unbound_parameters"]
        raise GuardError(
            f"线路包含未绑定参数 {params}，请先绑定全部参数后再评估或提交。"
            f"Circuit contains unbound parameters {params}; bind all parameters before evaluating or submitting."
        )
    if amplitude_index is not None:
        num_qubits = metrics["num_qubits"]
        if (
            not isinstance(amplitude_index, list)
            or len(amplitude_index) != 1
            or type(amplitude_index[0]) is not int
            or not (0 <= amplitude_index[0] < (1 << num_qubits))
        ):
            raise GuardError(
                f"amplitude_index={amplitude_index!r} 无效，必须为长度为 1 的整数列表且满足 0 <= index < 2**{num_qubits}。"
                f"Invalid amplitude_index {amplitude_index!r}; must be a single-element int list with 0 <= index < 2**{num_qubits}."
            )

    parsed_observable = circuits.parse_observable(observable) if (primitive == "estimator" and observable is not None) else None

    if goal == "offline":
        backends = [_local_backend_summary()]
        cloud_configured = is_cloud_configured()
    else:
        listed = list_backends(include_local=True)
        backends = listed["backends"]
        cloud_configured = listed["cloud_configured"]

    return recommend.recommend_backends(
        metrics,
        backends,
        cloud_configured=cloud_configured,
        primitive=primitive,
        parsed_observable=parsed_observable,
        shots=shots,
        goal=goal,
        require_session=require_session,
        amplitude_index=amplitude_index,
    )


def transpile_circuit(
    qasm2_source: str,
    backend_name: str = LOCAL_BACKEND_NAME,
    *,
    optimization_level: int = 2,
    seed_transpiler: int | None = None,
    check_faulty: bool = False,
    local_engine: str | None = None,
) -> dict[str, Any]:
    """Transpile an OpenQASM 2.0 circuit for ``backend_name`` without submitting a job."""
    _check_optimization_level(optimization_level)
    circuit = circuits.parse_qasm(qasm2_source)
    input_stats = circuits.summarize_circuit(circuit)
    backend, is_local, engine = _resolve_backend(backend_name, local_engine=local_engine)

    with capture_sdk_io() as caught_warnings:
        pm = generate_preset_pass_manager(
            backend=backend,
            optimization_level=optimization_level,
            seed_transpiler=seed_transpiler,
        )
        transpiled = pm.run(circuit)
        if check_faulty and not is_local:
            backend.check_faulty(transpiled)
        transpiled_qasm = qasm2.dumps(transpiled)

    result: dict[str, Any] = {
        "backend_name": backend.name,
        "is_local": is_local,
        "optimization_level": optimization_level,
        "input_stats": input_stats,
        "transpiled_stats": circuits.summarize_circuit(transpiled),
        "transpiled_qasm2": transpiled_qasm,
    }
    if engine is not None:
        result["local_engine"] = engine
    if caught_warnings:
        result["warnings"] = caught_warnings
    return result


# ==========================================================================
# Session management
# ==========================================================================


def create_session(
    backend_name: str,
    max_time_seconds: int | None = None,
) -> dict[str, Any]:
    """Create and register a cloud Session for exclusive backend execution."""
    backend, is_local, _ = _resolve_backend(backend_name)
    if is_local:
        raise GuardError("Backend 'FAS-LOCAL' does not support Session mode.")
    with capture_sdk_io() as caught_warnings:
        session = Session(backend=backend, max_time=max_time_seconds)
    tracked = TrackedSession(
        session_id=session.session_id,
        backend_name=backend.name,
        session=session,
        max_time_seconds=max_time_seconds,
    )
    store.register_session(tracked)
    response: dict[str, Any] = {
        "session_id": tracked.session_id,
        "backend_name": tracked.backend_name,
        "max_time_seconds": max_time_seconds,
        "created_at": tracked.created_at,
        "tracked_in_mcp": True,
    }
    if caught_warnings:
        response["warnings"] = caught_warnings
    return response


def list_sessions() -> dict[str, Any]:
    """List pending and active cloud Sessions for the current user."""
    service = get_service()
    with capture_sdk_io():
        sessions = service.list_sessions()
    tracked_ids = store.tracked_session_ids()
    enriched: list[dict[str, Any]] = []
    for item in sessions:
        entry = to_jsonable(dict(item)) if isinstance(item, dict) else {"raw": to_jsonable(item)}
        sid = entry.get("session_id") or entry.get("sessionId")
        entry["tracked_in_mcp"] = sid in tracked_ids if isinstance(sid, str) else False
        enriched.append(entry)
    return {"total": len(enriched), "sessions": enriched}


def _resolve_session_backend_name(
    session_id: str, backend_name: str | None
) -> tuple[TrackedSession | None, str]:
    sid = _validate_identifier(session_id, "session_id")
    tracked = store.get_session(sid)
    if tracked is not None:
        resolved_backend = (
            _validate_identifier(backend_name, "backend_name")
            if isinstance(backend_name, str) and backend_name.strip()
            else tracked.backend_name
        )
        return tracked, resolved_backend
    if not isinstance(backend_name, str) or not backend_name.strip():
        raise GuardError(
            f"Session '{sid}' was not created in this MCP server process; "
            "please also pass backend_name."
        )
    return None, _validate_identifier(backend_name, "backend_name")


def get_session(
    session_id: str,
    backend_name: str | None = None,
    *,
    include_jobs: bool = False,
) -> dict[str, Any]:
    """Return details, normalized status, and optionally jobs inside a Session."""
    tracked, resolved_backend = _resolve_session_backend_name(session_id, backend_name)
    sid = session_id.strip()
    with capture_sdk_io():
        if tracked is not None and resolved_backend == tracked.backend_name:
            details = tracked.session.details()
            raw_jobs = tracked.session.tasks() if include_jobs else None
        else:
            service = get_service()
            details = service.session_detail(sid, resolved_backend)
            raw_jobs = service.session_tasks(sid, resolved_backend) if include_jobs else None

    details_clean = to_jsonable(details)
    response: dict[str, Any] = {
        "session_id": sid,
        "backend_name": resolved_backend,
        "session_status": _extract_session_status(details_clean)
        if isinstance(details_clean, dict)
        else None,
        "tracked_in_mcp": tracked is not None,
        "detail": details_clean,
    }
    if include_jobs and raw_jobs is not None:
        jobs: list[dict[str, Any]] = []
        for item in raw_jobs:
            entry = to_jsonable(dict(item)) if isinstance(item, dict) else {"raw": to_jsonable(item)}
            if "instanceId" in entry and "job_id" not in entry:
                entry["job_id"] = entry["instanceId"]
            if "status" in entry and "job_status" not in entry:
                entry["job_status"] = _normalize_job_status(entry["status"])
            jobs.append(entry)
        response["job_total"] = len(jobs)
        response["jobs"] = jobs
    return response


def close_session(
    session_id: str, backend_name: str | None = None
) -> dict[str, Any]:
    """Close a cloud Session so it stops accepting new jobs.

    Queued jobs are cancelled by the server while running jobs finish.
    """
    tracked, resolved_backend = _resolve_session_backend_name(session_id, backend_name)
    sid = session_id.strip()
    with capture_sdk_io():
        if tracked is not None and resolved_backend == tracked.backend_name:
            close_resp = tracked.session.close()
        else:
            # GJQRuntimeService does not yet expose close_session publicly.
            close_resp = get_service()._client.close_session(sid, resolved_backend)
    store.mark_session_closed(sid)
    return {
        "session_id": sid,
        "backend_name": resolved_backend,
        "closed": True,
        "response": to_jsonable(close_resp),
    }


# ==========================================================================
# Compute submission (Sampler & Estimator)
# ==========================================================================


def _check_optimization_level(optimization_level: int) -> None:
    if type(optimization_level) is not int or optimization_level not in range(4):
        raise GuardError("optimization_level must be an integer between 0 and 3.")


def _check_shots(
    shots: int,
    *,
    backend_name: str,
    primitive: Literal["sampler", "estimator"],
) -> None:
    if type(shots) is not int:
        raise GuardError("shots must be an integer.")
    limit = config.max_shots()
    if backend_name == "MPS" and primitive == "estimator":
        if shots < 0:
            raise GuardError("shots must be >= 0 for MPS Estimator.")
    elif shots < 1:
        raise GuardError("shots must be >= 1.")
    if shots > limit:
        raise GuardError(f"shots={shots} exceeds GJQ_MAX_SHOTS={limit}.")


def _check_wait_timeout(wait_timeout: float) -> float:
    if isinstance(wait_timeout, bool) or not isinstance(wait_timeout, (int, float)) or wait_timeout <= 0:
        raise GuardError("wait_timeout must be a positive number of seconds.")
    return float(min(wait_timeout, config.max_wait_seconds()))


def _resolve_execution_target(
    *,
    backend_name: str | None,
    session_id: str | None,
    local_engine: str | None,
    local_seed: int | None,
) -> tuple[Any, Session | None, bool, str | None]:
    if session_id is not None and session_id.strip():
        sid = _validate_identifier(session_id, "session_id")
        if local_engine is not None or local_seed is not None:
            raise GuardError("local_engine and local_seed cannot be combined with session_id.")
        tracked = store.get_session(sid)
        if tracked is None:
            raise GuardError(
                f"Session '{sid}' is not tracked in this MCP server process. "
                "Create a session with create_session before submitting session jobs."
            )
        if tracked.closed:
            raise GuardError(f"Session '{sid}' is already closed.")
        if (
            backend_name is not None
            and backend_name.strip()
            and backend_name.strip() != tracked.backend_name
        ):
            raise GuardError(
                f"Session '{sid}' belongs to backend '{tracked.backend_name}', "
                f"not '{backend_name.strip()}'."
            )
        return tracked.session.backend, tracked.session, False, None

    if not backend_name or not backend_name.strip():
        raise GuardError("Either backend_name or session_id must be provided.")
    backend, is_local, engine = _resolve_backend(backend_name, local_engine=local_engine)
    if local_seed is not None and not is_local:
        raise GuardError("local_seed is only supported for backend_name='FAS-LOCAL'.")
    return backend, None, is_local, engine


def _prepare_circuit(
    backend: Any,
    qasm2_source: str,
    *,
    transpile: bool,
    optimization_level: int,
    seed_transpiler: int | None,
) -> QuantumCircuit:
    circuit = circuits.parse_qasm(qasm2_source)
    if transpile:
        pm = generate_preset_pass_manager(
            backend=backend,
            optimization_level=optimization_level,
            seed_transpiler=seed_transpiler,
        )
        circuit = pm.run(circuit)
    return circuit


def _build_primitive_options(
    *,
    simulator_config: dict[str, Any] | None,
    local_seed: int | None,
) -> dict[str, Any] | None:
    options: dict[str, Any] = {}
    if simulator_config is not None:
        options["simulator_config"] = simulator_config
    if local_seed is not None:
        options["seed"] = local_seed
    return options or None


def _finalize_submission_response(
    tracked: TrackedJob,
    *,
    wait: bool,
    wait_timeout: float,
    extra_warnings: list[str],
    final_layout: list[int] | None = None,
) -> dict[str, Any]:
    response: dict[str, Any] = {
        "job_id": tracked.job_id,
        "backend_name": tracked.backend_name,
        "primitive": tracked.primitive,
        "shots": tracked.shots,
        "is_local": tracked.is_local,
        "cloud_submissions_used": store.cloud_submission_count(),
    }
    if tracked.session_id is not None:
        response["session_id"] = tracked.session_id
    if tracked.local_engine is not None:
        response["local_engine"] = tracked.local_engine
    if final_layout is not None:
        response["final_index_layout"] = final_layout
    if extra_warnings:
        response["warnings"] = extra_warnings

    if tracked.is_local:
        with capture_sdk_io():
            local_res = tracked.job.result()
        response["job_status"] = "DONE"
        response["pending"] = False
        response["result"] = to_jsonable(local_res)
        return response

    if not wait:
        response["job_status"] = "QUEUED"
        response["pending"] = True
        return response

    polled = get_job(
        tracked.job_id,
        include_result=True,
        include_log=False,
        include_detail=False,
        wait=True,
        wait_timeout=wait_timeout,
    )
    response["job_status"] = polled["job_status"]
    response["pending"] = polled["pending"]
    if polled.get("timed_out"):
        response["timed_out"] = True
    if polled.get("error_code") is not None:
        response["error_code"] = polled["error_code"]
    if polled.get("failure_summary") is not None:
        response["failure_summary"] = polled["failure_summary"]
    response["result"] = polled.get("result")
    return response


def submit_sample(
    qasm2_source: str,
    backend_name: str | None = None,
    *,
    shots: int = 1024,
    optimization_level: int = 1,
    transpile: bool = True,
    seed_transpiler: int | None = None,
    session_id: str | None = None,
    simulator_config: dict[str, Any] | None = None,
    amplitude_index: list[int] | None = None,
    local_seed: int | None = None,
    local_engine: str | None = None,
    wait: bool = False,
    wait_timeout: float = 60.0,
) -> dict[str, Any]:
    """Submit a sampling job to ``FAS-LOCAL``, cloud simulator, or hardware."""
    _check_optimization_level(optimization_level)
    clamped_timeout = _check_wait_timeout(wait_timeout) if wait else wait_timeout
    backend, session, is_local, engine = _resolve_execution_target(
        backend_name=backend_name,
        session_id=session_id,
        local_engine=local_engine,
        local_seed=local_seed,
    )
    _check_shots(shots, backend_name=backend.name, primitive="sampler")

    with capture_sdk_io() as caught_warnings:
        circuit = _prepare_circuit(
            backend,
            qasm2_source,
            transpile=transpile,
            optimization_level=optimization_level,
            seed_transpiler=seed_transpiler,
        )

    options = _build_primitive_options(simulator_config=simulator_config, local_seed=local_seed)

    reserved_cloud = False
    if not is_local:
        store.reserve_cloud_slot(config.cloud_submission_limit())
        reserved_cloud = True

    try:
        with capture_sdk_io() as submit_warnings:
            sampler = Sampler(mode=session, options=options) if session is not None else Sampler(backend=backend, options=options)
            job = sampler.run(circuit, shots=shots, amplitude_index=amplitude_index)
            job_id = _extract_job_id(job)
    except Exception:
        if reserved_cloud:
            store.release_cloud_slot()
        raise

    all_warnings = list(dict.fromkeys([*caught_warnings, *submit_warnings]))
    tracked = TrackedJob(
        job_id=job_id,
        job=job,
        backend_name=backend.name,
        primitive="sampler",
        shots=shots,
        is_local=is_local,
        session_id=session.session_id if session is not None else None,
        local_engine=engine,
        warnings=all_warnings,
    )
    store.register_job(tracked)

    summary = circuits.summarize_circuit(circuit)
    return _finalize_submission_response(
        tracked,
        wait=wait,
        wait_timeout=clamped_timeout,
        extra_warnings=all_warnings,
        final_layout=summary.get("final_index_layout"),
    )


def submit_estimate(
    qasm2_source: str,
    observable: str | list[Any],
    backend_name: str | None = None,
    *,
    shots: int = 1024,
    optimization_level: int = 1,
    transpile: bool = True,
    seed_transpiler: int | None = None,
    session_id: str | None = None,
    simulator_config: dict[str, Any] | None = None,
    amplitude_index: list[int] | None = None,
    local_seed: int | None = None,
    local_engine: str | None = None,
    wait: bool = False,
    wait_timeout: float = 60.0,
) -> dict[str, Any]:
    """Submit an expectation-value estimation job."""
    _check_optimization_level(optimization_level)
    clamped_timeout = _check_wait_timeout(wait_timeout) if wait else wait_timeout
    parsed_obs = circuits.parse_observable(observable)
    backend, session, is_local, engine = _resolve_execution_target(
        backend_name=backend_name,
        session_id=session_id,
        local_engine=local_engine,
        local_seed=local_seed,
    )
    _check_shots(shots, backend_name=backend.name, primitive="estimator")

    with capture_sdk_io() as caught_warnings:
        circuit = _prepare_circuit(
            backend,
            qasm2_source,
            transpile=transpile,
            optimization_level=optimization_level,
            seed_transpiler=seed_transpiler,
        )

    summary = circuits.summarize_circuit(circuit)
    final_layout = summary.get("final_index_layout")
    if (
        isinstance(parsed_obs, list)
        and final_layout is not None
        and final_layout != list(range(len(final_layout)))
    ):
        caught_warnings.append(
            "Named observable list qubits are not automatically remapped by "
            f"transpilation (final_index_layout={final_layout}); verify physical "
            "qubit indices or pass a Pauli string / pair list for automatic layout mapping."
        )

    options = _build_primitive_options(simulator_config=simulator_config, local_seed=local_seed)

    reserved_cloud = False
    if not is_local:
        store.reserve_cloud_slot(config.cloud_submission_limit())
        reserved_cloud = True

    try:
        with capture_sdk_io() as submit_warnings:
            estimator = Estimator(mode=session, options=options) if session is not None else Estimator(backend=backend, options=options)
            job = estimator.run(
                circuit,
                shots=shots,
                observable=parsed_obs,
                amplitude_index=amplitude_index,
            )
            job_id = _extract_job_id(job)
    except Exception:
        if reserved_cloud:
            store.release_cloud_slot()
        raise

    all_warnings = list(dict.fromkeys([*caught_warnings, *submit_warnings]))
    tracked = TrackedJob(
        job_id=job_id,
        job=job,
        backend_name=backend.name,
        primitive="estimator",
        shots=shots,
        is_local=is_local,
        session_id=session.session_id if session is not None else None,
        local_engine=engine,
        warnings=all_warnings,
    )
    store.register_job(tracked)

    return _finalize_submission_response(
        tracked,
        wait=wait,
        wait_timeout=clamped_timeout,
        extra_warnings=all_warnings,
        final_layout=final_layout,
    )


# ==========================================================================
# Job querying & listing
# ==========================================================================


def _read_job_log(tracked: TrackedJob | None, job_id: str) -> Any:
    if tracked is not None:
        with capture_sdk_io():
            return tracked.job.job_log()
    # GJQRuntimeService does not yet expose task_log publicly for untracked jobs.
    with capture_sdk_io():
        payload = get_service()._client.task_log(job_id)
    return payload.get("log") if isinstance(payload, dict) else payload


def _read_job_detail(tracked: TrackedJob | None, job_id: str) -> Any:
    if tracked is not None and tracked.is_local:
        return {
            "job_id": tracked.job_id,
            "instanceId": tracked.job_id,
            "backend_name": tracked.backend_name,
            "primitive": tracked.primitive,
            "shots": tracked.shots,
            "submit_time": tracked.submit_time,
            "local_engine": tracked.local_engine,
            "is_local": True,
        }
    with capture_sdk_io():
        detail = to_jsonable(get_service().task_detail(job_id))
    if isinstance(detail, dict) and "instanceId" in detail and "job_id" not in detail:
        detail["job_id"] = detail["instanceId"]
    return detail


def _poll_untracked_status(service: GJQRuntimeService, job_id: str, timeout: float) -> tuple[str | None, bool]:
    deadline = time.monotonic() + timeout
    interval = _POLL_INITIAL_INTERVAL
    first = True
    while True:
        with capture_sdk_io():
            state = _normalize_job_status(service.task_status(job_id))
        if state in TERMINAL_JOB_STATUSES:
            return state, False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return state, True
        time.sleep(min(interval, remaining))
        if not first:
            interval = min(interval * _POLL_BACKOFF_FACTOR, _POLL_MAX_INTERVAL)
        first = False


def get_job(
    job_id: str,
    *,
    include_result: bool = True,
    include_log: bool = False,
    include_detail: bool = False,
    wait: bool = False,
    wait_timeout: float = 30.0,
) -> dict[str, Any]:
    """Query a standalone, local, or Session job by ``job_id`` (cloud ``instanceId``)."""
    jid = _validate_identifier(job_id, "job_id")
    tracked = store.get_job(jid)
    clamped = _check_wait_timeout(wait_timeout) if wait else wait_timeout

    if tracked is not None:
        resp = _get_tracked_job(tracked, include_result=include_result, wait=wait, wait_timeout=clamped)
    else:
        resp = _get_untracked_job(jid, include_result=include_result, wait=wait, wait_timeout=clamped)

    if include_log:
        resp["log"] = _read_job_log(tracked, jid)
    if include_detail:
        resp["detail"] = _read_job_detail(tracked, jid)
    return resp


def _get_tracked_job(
    tracked: TrackedJob,
    *,
    include_result: bool,
    wait: bool,
    wait_timeout: float,
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "job_id": tracked.job_id,
        "backend_name": tracked.backend_name,
        "is_local": tracked.is_local,
        "result_source": "tracked_job",
    }
    if tracked.is_local:
        base["job_status"] = "DONE"
        base["pending"] = False
        if include_result:
            with capture_sdk_io():
                base["result"] = to_jsonable(tracked.job.result())
        return base

    # Refresh live status first so a previously timed-out wait recovers cleanly.
    with capture_sdk_io():
        status_info = tracked.job.status()
    state = status_info.get("status")
    error_code = status_info.get("error_code")

    timed_out = False
    if wait and state not in TERMINAL_JOB_STATUSES:
        try:
            with capture_sdk_io():
                if include_result:
                    result = tracked.job.result(timeout=wait_timeout)
                    return {
                        **base,
                        "job_status": "DONE",
                        "pending": False,
                        "timed_out": False,
                        "result": to_jsonable(result),
                    }
                tracked.job.wait_for_final_state(timeout=wait_timeout)
                state = getattr(tracked.job, "_status", {}).get("status")
                error_code = getattr(tracked.job, "_status", {}).get("error_code")
        except RuntimeJobFailureError as exc:
            failed_state = getattr(tracked.job, "_status", {}).get("status")
            if failed_state in {"ERROR", "CANCELLED"}:
                return {
                    **base,
                    "job_status": failed_state,
                    "error_code": getattr(tracked.job, "_status", {}).get("error_code"),
                    "pending": False,
                    "timed_out": False,
                    "failure_summary": str(exc),
                    **({"result": None} if include_result else {}),
                }
            raise
        except RuntimeJobTimeoutError:
            timed_out = True
            # Restore live server state because wait_for_final_state sets ERROR/1305 locally.
            try:
                with capture_sdk_io():
                    refreshed = tracked.job.status()
                state = refreshed.get("status") or state or "RUNNING"
                error_code = refreshed.get("error_code")
            except Exception:  # noqa: BLE001
                state = state or "RUNNING"

    if error_code is not None:
        base["error_code"] = error_code
    base["job_status"] = state
    base["pending"] = state not in TERMINAL_JOB_STATUSES
    if timed_out:
        base["timed_out"] = True

    if state in {"ERROR", "CANCELLED"}:
        if state == "ERROR":
            try:
                base["failure_summary"] = _extract_failure_summary(_read_job_log(tracked, tracked.job_id))
            except Exception:  # noqa: BLE001
                base["failure_summary"] = None
        if include_result:
            base["result"] = None
        return base

    if not include_result:
        return base

    if base["pending"]:
        base["result"] = None
        return base

    with capture_sdk_io():
        result = tracked.job.result(timeout=min(5.0, config.max_wait_seconds()))
    base["result"] = to_jsonable(result)
    return base


def _get_untracked_job(
    job_id: str,
    *,
    include_result: bool,
    wait: bool,
    wait_timeout: float,
) -> dict[str, Any]:
    service = get_service()
    timed_out = False
    if wait:
        state, timed_out = _poll_untracked_status(service, job_id, wait_timeout)
    else:
        with capture_sdk_io():
            state = _normalize_job_status(service.task_status(job_id))

    base: dict[str, Any] = {
        "job_id": job_id,
        "job_status": state,
        "pending": state not in TERMINAL_JOB_STATUSES,
        "is_local": False,
        "result_source": "cloud_raw",
    }
    if timed_out:
        base["timed_out"] = True

    if state in {"ERROR", "CANCELLED"}:
        if state == "ERROR":
            try:
                base["failure_summary"] = _extract_failure_summary(_read_job_log(None, job_id))
            except Exception:  # noqa: BLE001
                base["failure_summary"] = None
        if include_result:
            base["result"] = None
        return base

    if not include_result:
        return base

    if base["pending"]:
        base["result"] = None
        return base

    with capture_sdk_io():
        raw = service.task_result(job_id)
    base["note"] = (
        "Job was not submitted in this MCP server process; returning the raw "
        "cloud payload from GJQRuntimeService.task_result()."
    )
    base["result"] = to_jsonable(raw)
    return base


def list_jobs(include_local: bool = True) -> dict[str, Any]:
    """List current user's cloud jobs and/or local ``FAS-LOCAL`` jobs from this process."""
    jobs: list[dict[str, Any]] = []
    if include_local:
        for tracked in store.list_local_jobs():
            jobs.append(
                {
                    "job_id": tracked.job_id,
                    "job_status": "DONE",
                    "backend_name": tracked.backend_name,
                    "primitive": tracked.primitive,
                    "shots": tracked.shots,
                    "submit_time": tracked.submit_time,
                    "is_local": True,
                }
            )

    cloud_configured = is_cloud_configured()
    if cloud_configured:
        with capture_sdk_io():
            cloud_tasks = get_service().list_tasks()
        for item in cloud_tasks:
            entry = to_jsonable(dict(item)) if isinstance(item, dict) else {"raw": to_jsonable(item)}
            if "instanceId" in entry and "job_id" not in entry:
                entry["job_id"] = entry["instanceId"]
            if "task_state" in entry and "job_status" not in entry:
                entry["job_status"] = _normalize_job_status(entry["task_state"])
            entry["is_local"] = False
            jobs.append(entry)
    elif not include_local:
        get_service()

    return {
        "total": len(jobs),
        "cloud_configured": cloud_configured,
        "jobs": jobs,
    }
