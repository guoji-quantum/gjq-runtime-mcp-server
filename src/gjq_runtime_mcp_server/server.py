"""FastMCP server exposing the GuoJi / CETC-ICQ Quantum Cloud Platform (gjq-client 0.2.4).

All synchronous SDK operations run inside ``asyncio.to_thread`` so the MCP
event loop is never blocked. Every tool returns a JSON-serializable dict with
``"ok": true`` on success or ``"ok": false`` on tool execution error.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from dotenv import load_dotenv
from fastmcp import FastMCP
import gjq_client
from gjq_client.local.client import LOCAL_BACKEND_NAME
from gjq_client.utils.exceptions import APIError, AuthenticationError
import qiskit

from . import circuits, recommend, runtime

load_dotenv()

__version__ = "0.2.0"

_SERVER_INSTRUCTIONS = (
    "MCP server for the GuoJi / CETC-ICQ Quantum Cloud Platform (gjq-client 0.2.4). "
    "All circuits must be valid OpenQASM 2.0 (parameter 'qasm2'). "
    "Every tool returns {'ok': true | false, ...}. "
    "当用户未指定后端，或准备向云端 / MPS 提交较复杂线路时，请先调用只读工具 recommend_backend 估算指标并检查预警；"
    "若返回 needs_user_confirmation=true（如首选为真机、触发 MPS 预警或无可用后端），先向用户说明风险与备选后端，确认后再提交。"
    "When the user does not specify a backend or plans to submit a complex circuit to the cloud/MPS, "
    "call the read-only recommend_backend tool first; if needs_user_confirmation is true, explain risks "
    "and alternatives to the user and confirm before submitting. "
    "Use backend_name='FAS-LOCAL' for fast offline statevector simulation (up to 20 qubits, "
    "no API key needed). Call get_account_info to inspect cloud account status, local "
    "simulator capabilities, and cloud quota. Read gjq://guide for MPS presets, "
    "observable formats, and Session rules."
)

mcp = FastMCP(
    name="gjq-runtime",
    version=__version__,
    instructions=_SERVER_INSTRUCTIONS,
)

_READ_ONLY = {"readOnlyHint": True, "openWorldHint": True}
_READ_ONLY_LOCAL = {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}
_MUTATING_SUBMIT = {"destructiveHint": False, "idempotentHint": False, "openWorldHint": True}
_DESTRUCTIVE = {"destructiveHint": True, "idempotentHint": True, "openWorldHint": True}


async def _run(func, /, *args, **kwargs) -> Any:
    return await asyncio.to_thread(func, *args, **kwargs)


def _ok(**data: Any) -> dict[str, Any]:
    return {"ok": True, **data}


def _err(exc: Exception) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": False,
        "error": str(exc),
        "error_type": type(exc).__name__,
    }
    if isinstance(exc, (APIError, AuthenticationError)) and exc.status_code is not None:
        payload["http_status"] = exc.status_code
    return payload


# ==========================================================================
# Account & runtime info (2 tools)
# ==========================================================================


@mcp.tool(annotations={"destructiveHint": False, "idempotentHint": True, "openWorldHint": True})
async def configure_account(
    api_key: str,
    channel: str = "gjq_cloud",
    persist: bool = True,
) -> dict[str, Any]:
    """Configure and authenticate a GuoJi Quantum cloud account.

    - ``api_key``: obtain from ``https://www.tiangongqs.com/cloud/circuit``.
    - ``channel``: must be ``"gjq_cloud"`` (for offline simulation, use
      ``backend_name="FAS-LOCAL"`` without calling this tool).
    - ``persist``: when True (default), saves credentials with owner-only
      permissions to ``~/.gjq_client/gjq_client_account.json``; when False,
      keeps credentials only in server memory for this process.

    Endpoint overrides (``GJQ_BASE_URL`` / ``GJQ_BACKEND_URL``) are only read
    from the server environment and cannot be altered via tool arguments.

    SECURITY: passing ``api_key`` as a tool argument places it in LLM context
    and transport logs. Prefer setting ``GJQ_API_KEY`` in the MCP environment
    when possible.
    """
    try:
        account = await _run(
            runtime.configure_account,
            api_key,
            channel,
            persist=persist,
        )
        return _ok(account=account)
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool(annotations=_READ_ONLY_LOCAL)
async def get_account_info() -> dict[str, Any]:
    """Inspect service/SDK versions, cloud account status (API key masked), local simulator capabilities, and cloud quota.

    Note: ``ok: true`` means the lookup succeeded; check ``account.configured``
    to determine whether a cloud API key is configured. When unconfigured,
    ``account.api_key_url`` and ``account.next_step`` explain how to obtain and
    configure a key (or run offline on ``FAS-LOCAL``).
    """
    try:
        account = await _run(runtime.active_account_info)
        return _ok(
            service={
                "name": "gjq-runtime-mcp-server",
                "version": __version__,
                "gjq_client_version": gjq_client.__version__,
                "qiskit_version": qiskit.__version__,
            },
            account=account,
            local_simulator=runtime.local_simulator_info(),
            cloud_quota=runtime.cloud_quota_info(),
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


# ==========================================================================
# Backends & transpilation (3 tools)
# ==========================================================================


@mcp.tool(annotations=_READ_ONLY)
async def list_backends(
    include_local: bool = True,
    min_qubits: int | None = None,
    simulator: bool | None = None,
    session_capable: bool | None = None,
    least_busy_first: bool = False,
) -> dict[str, Any]:
    """List available quantum backends with optional filters and queue-depth sorting.

    Works offline when ``include_local=True`` (returns ``FAS-LOCAL`` even without
    a cloud API key). Each entry includes ``name``, ``type``, ``max_qubits``,
    ``available_qubits``, ``pending_jobs``, ``job_mode`` (e.g. ``["job", "session"]``),
    ``is_local``, and ``is_simulator``.

    - ``min_qubits``: minimum available qubits required.
    - ``simulator``: True for simulators only, False for real QPUs only, None for any.
    - ``session_capable``: True to restrict to backends supporting ``"session"`` mode.
    - ``least_busy_first``: sort ascending by ``pending_jobs`` (replaces a separate least-busy tool).
    """
    try:
        return _ok(
            **(
                await _run(
                    runtime.list_backends,
                    include_local,
                    min_qubits=min_qubits,
                    simulator=simulator,
                    session_capable=session_capable,
                    least_busy_first=least_busy_first,
                )
            )
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool(annotations=_READ_ONLY)
async def get_backend_info(
    backend_name: str,
    include_properties: bool = False,
    refresh_properties: bool = False,
    local_engine: str | None = None,
) -> dict[str, Any]:
    """Get live status, static configuration, and optional hardware calibration properties for a backend.

    Works for both ``FAS-LOCAL`` and cloud backends.
    - ``include_properties``: set True to also fetch calibration data (T1/T2, gate
      errors); returns ``null`` for simulators.
    - ``refresh_properties``: force refresh calibration data from the cloud.
    - ``local_engine``: only for ``FAS-LOCAL`` (``"auto"`` / ``"aer"`` / ``"statevector"``).
    """
    try:
        info = await _run(
            runtime.backend_info,
            backend_name,
            include_properties=include_properties,
            refresh_properties=refresh_properties,
            local_engine=local_engine,
        )
        return _ok(**info)
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool(annotations=_READ_ONLY)
async def recommend_backend(
    qasm2: str,
    primitive: Literal["sampler", "estimator"] = "sampler",
    observable: str | list[Any] | None = None,
    shots: int | None = None,
    goal: Literal["auto", "fast", "exact", "hardware", "offline"] = "auto",
    require_session: bool = False,
    amplitude_index: list[int] | None = None,
) -> dict[str, Any]:
    """根据原始 OpenQASM 2.0 线路估算指标，筛选并推荐合适的执行后端（只读，不提交作业、不消耗云端配额）。

    Estimate circuit metrics from source OpenQASM 2.0, filter by hard backend
    constraints (including MPS hard blocks), attach MPS pre-flight warnings, and
    rank eligible backends using live queue depth. Read-only; consumes zero quota.

    注意：所有指标均为转译前估算；若返回 ``needs_user_confirmation=true``（例如首选真机、
    触发 MPS 预警或无可用后端），请先向用户说明原因与备选方案，确认后再调用
    ``run_sampler`` 或 ``run_estimator``。
    """
    try:
        result = await _run(
            runtime.recommend_backend,
            qasm2,
            primitive=primitive,
            observable=observable,
            shots=shots,
            goal=goal,
            require_session=require_session,
            amplitude_index=amplitude_index,
        )
        return _ok(**result)
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool(annotations=_READ_ONLY)
async def transpile_circuit(
    qasm2: str,
    backend_name: str = LOCAL_BACKEND_NAME,
    optimization_level: int = 2,
    seed_transpiler: int | None = None,
    check_faulty: bool = False,
    local_engine: str | None = None,
) -> dict[str, Any]:
    """Transpile an OpenQASM 2.0 circuit for a target backend without submitting a job.

    Returns ``transpiled_qasm2``, input/output circuit statistics, and final
    qubit layout. Consumes zero cloud submission quota.
    """
    try:
        result = await _run(
            runtime.transpile_circuit,
            qasm2,
            backend_name=backend_name,
            optimization_level=optimization_level,
            seed_transpiler=seed_transpiler,
            check_faulty=check_faulty,
            local_engine=local_engine,
        )
        return _ok(**result)
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


# ==========================================================================
# Execution primitives (2 tools)
# ==========================================================================


@mcp.tool(annotations=_MUTATING_SUBMIT)
async def run_sampler(
    qasm2: str,
    backend_name: str | None = None,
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
    """Run a quantum sampling job from an OpenQASM 2.0 circuit.

    未指定后端或准备提交较大/复杂线路到云端 / MPS 时，建议先调用 ``recommend_backend`` 预检；
    本工具不会自动替换用户显式指定的 ``backend_name``。
    Call ``recommend_backend`` first when no backend is specified or the circuit
    is complex; this tool never overrides an explicit ``backend_name``.

    Provide either ``backend_name`` (e.g. ``"FAS-LOCAL"``, ``"FAS-CPU"``, ``"MPS"``,
    ``"Guoji08"``) or ``session_id`` (from ``create_session``).

    Backend-specific requirements:
    - ``FAS-LOCAL``: offline local simulator (<= 20 qubits, 1..100000 shots),
      supports ``local_seed`` (int in ``0..2**64-1``) and ``local_engine``
      (``"auto"`` / ``"aer"`` / ``"statevector"``). Completes synchronously and
      returns ``result`` immediately (with ``counts`` and ``seed``).
    - ``MPS``: 2..1000 qubits, positive ``shots``, requires ``simulator_config``
      (e.g. ``{"preset": "fast", "runtime": {"num_gpus": 1}}`` or ``expert``
      with ``max_bond_dimension`` in ``2..1024``). Returns ``counts`` and
      ``probabilities``.
    - ``SAS-CPU`` / ``SAS-GPU``: requires single-element ``amplitude_index``
      (e.g. ``[0]``).

    Set ``wait=True`` to wait up to ``wait_timeout`` seconds for cloud results in
    one call; otherwise returns ``job_id`` immediately for querying via ``get_job``.
    """
    try:
        res = await _run(
            runtime.submit_sample,
            qasm2,
            backend_name,
            shots=shots,
            optimization_level=optimization_level,
            transpile=transpile,
            seed_transpiler=seed_transpiler,
            session_id=session_id,
            simulator_config=simulator_config,
            amplitude_index=amplitude_index,
            local_seed=local_seed,
            local_engine=local_engine,
            wait=wait,
            wait_timeout=wait_timeout,
        )
        return _ok(**res)
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool(annotations=_MUTATING_SUBMIT)
async def run_estimator(
    qasm2: str,
    observable: str | list[Any],
    backend_name: str | None = None,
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
    """Run an expectation-value estimation job from an OpenQASM 2.0 circuit and an observable.

    未指定后端或准备提交较大/复杂线路到云端 / MPS 时，建议先调用 ``recommend_backend`` 预检；
    本工具不会自动替换用户显式指定的 ``backend_name``。
    Call ``recommend_backend`` first when no backend is specified or the circuit
    is complex; this tool never overrides an explicit ``backend_name``.

    ``observable`` supports three formats:
    1. Pauli string: ``"ZZ"``
    2. Pauli-coefficient pair list: ``[["ZZ", 0.5], ["XI", 0.8]]``
       (evaluated as a single Hamiltonian sum named ``"observable"`` on
       ``MPS``/``Guoji04``/``Guoji08``; client-side I/Z sum on ``FAS-*``/``FAS-LOCAL``)
    3. Named observable list (for ``MPS``, ``Guoji04``, ``Guoji08`` only):
       ``[{"name": "energy", "terms": [{"coeff": 0.5, "pauli": "ZZ", "qubits": [0, 1]}]}]``

    Backend notes:
    - ``MPS``: requires ``simulator_config``; supports X/Y/Z multi-qubit Pauli
      sums, ``shots=0`` (exact expectation), and circuits without ``measure``.
    - ``Guoji04`` / ``Guoji08``: supports X/Y/Z named sums with positive
      ``shots`` and auto-normalizes terminal measurements.
    - ``FAS-LOCAL`` / ``FAS-CPU`` / ``FAS-GPU`` / ``SAS-*``: non-identity I/Z
      observables only; circuits must include measurements covering the observable
      qubits. ``FAS-LOCAL`` rejects named observable lists, supports ``local_seed``
      and ``local_engine``, and completes immediately.
    """
    try:
        res = await _run(
            runtime.submit_estimate,
            qasm2,
            observable,
            backend_name,
            shots=shots,
            optimization_level=optimization_level,
            transpile=transpile,
            seed_transpiler=seed_transpiler,
            session_id=session_id,
            simulator_config=simulator_config,
            amplitude_index=amplitude_index,
            local_seed=local_seed,
            local_engine=local_engine,
            wait=wait,
            wait_timeout=wait_timeout,
        )
        return _ok(**res)
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


# ==========================================================================
# Job management (2 tools)
# ==========================================================================


@mcp.tool(annotations=_READ_ONLY)
async def list_jobs(include_local: bool = True) -> dict[str, Any]:
    """List current user's cloud jobs and/or local ``FAS-LOCAL`` jobs from this server process.

    Note: does NOT include cloud Sessions; call ``list_sessions`` to list Sessions.
    Each job entry includes ``job_id`` (matching the cloud platform's ``instanceId``),
    normalized ``job_status``, and ``is_local``.
    """
    try:
        return _ok(**(await _run(runtime.list_jobs, include_local)))
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool(annotations=_READ_ONLY)
async def get_job(
    job_id: str,
    include_result: bool = True,
    include_log: bool = False,
    include_detail: bool = False,
    wait: bool = False,
    wait_timeout: float = 30.0,
) -> dict[str, Any]:
    """Query status, result, execution log, and/or metadata for any job by ``job_id``.

    Works uniformly for standalone cloud jobs, local ``FAS-LOCAL`` jobs, and
    individual jobs inside a Session (pass the job's ``job_id`` / ``instanceId``).

    - Non-blocking by default (``wait=False``): returns ``pending: true`` and
      ``result: null`` while ``INITIALIZING`` / ``QUEUED`` / ``RUNNING``.
    - Set ``wait=True`` to wait up to ``wait_timeout`` seconds (capped by
      ``GJQ_MAX_WAIT_SECONDS``). If it times out, returns ``timed_out: true``
      and ``pending: true`` so you can continue polling the same ``job_id``.
    - Jobs submitted in this MCP server process return decoded ``RuntimeJob``
      results (``result_source: "tracked_job"``). External/historical jobs
      return raw cloud payloads (``result_source: "cloud_raw"``).
    - Set ``include_result=False`` for lightweight status-only polling.
    """
    try:
        return _ok(
            **(
                await _run(
                    runtime.get_job,
                    job_id,
                    include_result=include_result,
                    include_log=include_log,
                    include_detail=include_detail,
                    wait=wait,
                    wait_timeout=wait_timeout,
                )
            )
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


# ==========================================================================
# Session lifecycle (4 tools)
# ==========================================================================


@mcp.tool(annotations=_READ_ONLY)
async def list_sessions() -> dict[str, Any]:
    """List the current user's pending and active cloud Sessions."""
    try:
        return _ok(**(await _run(runtime.list_sessions)))
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool(annotations=_MUTATING_SUBMIT)
async def create_session(
    backend_name: str,
    max_time_seconds: int | None = None,
) -> dict[str, Any]:
    """Create a server-managed Session for exclusive cloud backend resources.

    Choose a cloud backend whose ``job_mode`` includes ``"session"`` in
    ``list_backends(session_capable=True)``. ``max_time_seconds`` is optional
    lifetime in seconds (``60..28800``). Pass the returned ``session_id`` to
    ``run_sampler`` or ``run_estimator``, and call ``close_session`` when done.
    """
    try:
        return _ok(**(await _run(runtime.create_session, backend_name, max_time_seconds)))
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool(annotations=_READ_ONLY)
async def get_session(
    session_id: str,
    backend_name: str | None = None,
    include_jobs: bool = False,
) -> dict[str, Any]:
    """Get details, normalized status, and optionally the jobs submitted inside a Session.

    ``backend_name`` may be omitted for sessions created in this MCP server process.
    When ``include_jobs=True``, returns ``job_total`` and ``jobs`` (each entry
    includes ``job_id`` matching ``instanceId`` so it can be passed directly to
    ``get_job``).
    """
    try:
        return _ok(
            **(
                await _run(
                    runtime.get_session,
                    session_id,
                    backend_name,
                    include_jobs=include_jobs,
                )
            )
        )
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool(annotations=_DESTRUCTIVE)
async def close_session(
    session_id: str,
    backend_name: str | None = None,
) -> dict[str, Any]:
    """Close a cloud Session so it stops accepting new jobs.

    The server cancels queued jobs while running jobs continue to completion.
    ``backend_name`` may be omitted for sessions created in this MCP server process.
    """
    try:
        return _ok(**(await _run(runtime.close_session, session_id, backend_name)))
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


# ==========================================================================
# MCP Resources (3 resources)
# ==========================================================================


@mcp.resource("gjq://guide")
def platform_guide() -> dict[str, Any]:
    """Machine-readable capability guide for gjq-client 0.2.4 backends and primitives."""
    return {
        "sdk_version": gjq_client.__version__,
        "circuit_format": "OpenQASM 2.0 (parameter name: qasm2)",
        "backends": {
            "FAS-LOCAL": {
                "offline": True,
                "max_qubits": 20,
                "shots_range": [1, 100000],
                "local_engines": ["auto", "aer", "statevector"],
                "supports_local_seed": True,
                "supports_session": False,
                "supports_estimator_named_list": False,
                "estimator_paulis": ["I", "Z"],
                "notes": (
                    "Requires measurements, rejects reset / post-measurement ops / "
                    "ControlFlowOp and pure-identity Estimator terms. Completes "
                    "synchronously and returns counts + seed."
                ),
            },
            "FAS-CPU / FAS-GPU": {
                "offline": False,
                "estimator_paulis": ["I", "Z"],
                "notes": (
                    "Cloud full-amplitude simulators. Require measurements; "
                    "reject pure-identity Estimator terms."
                ),
            },
            "SAS-CPU / SAS-GPU": {
                "offline": False,
                "requires_amplitude_index": True,
                "amplitude_index_rule": "Single-element list [k] with 0 <= k < 2**num_qubits.",
            },
            "MPS": {
                "offline": False,
                "qubits_range": [2, 1000],
                "sampler_shots_range": [1, 1000000],
                "estimator_shots_range": [0, 1000000],
                "requires_simulator_config": True,
                "presets": ["fast", "balanced", "accurate", "expert"],
                "simple_preset_example": {
                    "preset": "fast",
                    "runtime": {"num_gpus": 1},
                },
                "expert_constraints": {
                    "dtype": ["complex64", "complex128"],
                    "runtime.num_gpus": [1, 2],
                    "mps.max_bond_dimension": [2, 1024],
                    "mps.abs_cutoff": [1e-18, 1e-2],
                    "mps.rel_cutoff": [1e-18, 1e-2],
                    "mps.discarded_weight_cutoff": [1e-18, 1e-4],
                    "svd.algorithm": ["gesvd", "gesvdp", "gesvdj"],
                },
                "estimator_paulis": ["I", "X", "Y", "Z"],
                "supports_estimator_named_list": True,
                "workload_guardrails": {
                    "note": (
                        "以下阈值与 gjq-client 0.2.4 submit_payload.py 对齐；recommend_backend 基于原始 QASM 估算，"
                        "SDK 在提交前按编译后 steps 执行最终校验。"
                        "Thresholds mirror gjq-client 0.2.4 submit_payload.py; recommend_backend estimates from "
                        "source QASM while the SDK enforces them on compiled steps before HTTP submission."
                    ),
                    "hard_blocks": {
                        "gate_count_gte": recommend.MPS_GATE_REJECTION,
                        "post_measurement_ops_on_same_qubit": True,
                    },
                    "warnings": {
                        "gate_count_gte": recommend.MPS_GATE_WARNING,
                        "wide_circuit": {
                            "num_qubits_gte": recommend.MPS_WIDE_QUBITS,
                            "compute_depth_gt": recommend.MPS_RECOMMENDED_DEPTH,
                        },
                        "high_entanglement": {
                            "three_plus_qubit_gates_gte": recommend.MPS_3Q_GATE_WARNING,
                            "or_entangling_depth_gt": recommend.MPS_ENTANGLING_DEPTH_WARNING,
                            "and_non_local_gates_gte": recommend.MPS_NON_LOCAL_GATE_WARNING,
                            "prefer_fas_when_num_qubits_lte": recommend.MPS_FAS_RECOMMEND_MAX_QUBITS,
                        },
                    },
                },
                "notes": (
                    "Sampler returns integer counts + probabilities. Estimator supports "
                    "shots=0, multi-qubit Pauli sums, and circuits without measurements."
                ),
            },
            "Guoji04 / Guoji08": {
                "offline": False,
                "estimator_paulis": ["I", "X", "Y", "Z"],
                "supports_estimator_named_list": True,
                "notes": (
                    "Real hardware with native Estimator named-sum support, automatic "
                    "terminal measurement normalization, and float-probability count recovery."
                ),
            },
            "Baihua": {
                "offline": False,
                "estimator_paulis": ["I", "Z"],
                "notes": "Real superconducting hardware. Transpile before submission.",
            },
        },
        "session_rules": {
            "max_time_seconds_range": [60, 28800],
            "close_semantics": (
                "close_session stops accepting new jobs, cancels queued jobs on the server, "
                "and lets running jobs finish. Session.cancel() was removed in 0.2.2."
            ),
            "querying_session_jobs": (
                "Call get_session(session_id, include_jobs=True) to list jobs inside a "
                "Session, then pass any job's job_id (same as instanceId) to get_job."
            ),
        },
        "observable_formats": {
            "pauli_string": "ZZ",
            "pauli_coeff_pairs": [["ZZ", 0.5], ["XI", 0.8]],
            "named_list": [
                {
                    "name": "energy",
                    "terms": [
                        {"coeff": 0.5, "pauli": "ZZ", "qubits": [0, 1]},
                        {"coeff": 0.8, "pauli": "X", "qubits": [1]},
                    ],
                }
            ],
        },
    }


@mcp.resource("circuits://list")
def list_example_circuits() -> list[dict[str, Any]]:
    """Catalog of built-in example OpenQASM 2.0 circuits."""
    return circuits.EXAMPLE_CATALOG


@mcp.resource("circuits://{name}")
def example_circuit(name: str) -> str:
    """Return an example circuit as an OpenQASM 2.0 string."""
    qasm = circuits.EXAMPLES.get(name)
    if qasm is None:
        available = ", ".join(sorted(circuits.EXAMPLES))
        raise ValueError(f"Unknown circuit '{name}'. Available: {available}")
    return qasm


def run() -> None:
    mcp.run()
