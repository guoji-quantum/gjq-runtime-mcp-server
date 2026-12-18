"""Rule-based backend recommendation and MPS pre-flight estimation (read-only).

All user/AI-facing messages place an explicit Chinese explanation before English.
"""

from __future__ import annotations

from typing import Any

from gjq_client.local.client import LOCAL_MAX_SHOTS

# shortcut: mirrors gjq-client 0.2.4 submit_payload.py thresholds and backend capabilities;
# replace with a public SDK preflight API when gjq-client exposes one.
MPS_MIN_QUBITS = 2
MPS_MAX_SHOTS = 1_000_000
MPS_GATE_WARNING = 50_000
MPS_GATE_REJECTION = 100_000
MPS_WIDE_QUBITS = 100
MPS_RECOMMENDED_DEPTH = 20
MPS_3Q_GATE_WARNING = 100
MPS_NON_LOCAL_GATE_WARNING = 500
MPS_ENTANGLING_DEPTH_WARNING = 100
MPS_FAS_RECOMMEND_MAX_QUBITS = 32

_FAS_CLOUD_BACKENDS = frozenset({"FAS-CPU", "FAS-GPU"})
_SAS_BACKENDS = frozenset({"SAS-CPU", "SAS-GPU"})
_EXTENDED_ESTIMATOR_BACKENDS = frozenset({"MPS", "Guoji04", "Guoji08"})

VALID_PRIMITIVES = frozenset({"sampler", "estimator"})
VALID_GOALS = frozenset({"auto", "fast", "exact", "hardware", "offline"})


def _observable_flags(parsed_observable: Any) -> tuple[bool, bool, bool]:
    """Return ``(is_named, has_xy, has_pure_identity)`` for a normalized observable."""
    if parsed_observable is None:
        return False, False, False
    if isinstance(parsed_observable, list):
        labels = [term["pauli"] for entry in parsed_observable for term in entry["terms"]]
        is_named = True
    else:
        labels = parsed_observable.paulis.to_labels()
        is_named = False
    has_xy = any("X" in label or "Y" in label for label in labels)
    has_pure_identity = any(set(label) <= {"I"} for label in labels)
    return is_named, has_xy, has_pure_identity


def evaluate_mps_rules(metrics: dict[str, Any]) -> tuple[list[str], list[str], bool]:
    """Evaluate MPS hard blocks and soft warnings; return ``(blocks, warnings, prefer_fas)``."""
    blocks: list[str] = []
    warnings: list[str] = []
    prefer_fas = False

    num_qubits = metrics["num_qubits"]
    gate_count = metrics["gate_count"]
    compute_depth = metrics["compute_depth"]
    ent_depth = metrics["entangling_depth"]
    three_plus = metrics["three_plus_qubit_gates"]
    non_local = metrics["non_local_gates"]

    if metrics["has_post_measurement_ops"]:
        blocks.append(
            "同一比特在测量后存在计算门，MPS 不支持测量后操作，提交会被拒绝。"
            "Post-measurement gate detected on the same qubit; MPS rejects post-measurement operations."
        )
    if gate_count >= MPS_GATE_REJECTION:
        blocks.append(
            f"估算总计算门数为 {gate_count}，达到或超过 MPS 硬拦截上限 {MPS_GATE_REJECTION}，"
            f"提交会被拒绝，请先精简线路。"
            f"Estimated gate count is {gate_count} (>= MPS hard limit {MPS_GATE_REJECTION}); "
            f"submission will be rejected."
        )
        return blocks, warnings, prefer_fas

    if gate_count >= MPS_GATE_WARNING:
        warnings.append(
            f"【MPS 预警】估算总计算门数为 {gate_count}（预警阈值 {MPS_GATE_WARNING}，"
            f"硬拦截上限 {MPS_GATE_REJECTION}），运行耗时与资源消耗可能较高。"
            f"[MPS Warning] Estimated gate count is {gate_count} "
            f"(warning threshold: {MPS_GATE_WARNING}; limit: {MPS_GATE_REJECTION}); "
            f"runtime and resource usage may be high."
        )
    if num_qubits >= MPS_WIDE_QUBITS and compute_depth > MPS_RECOMMENDED_DEPTH:
        warnings.append(
            f"【MPS 预警】线路为 {num_qubits} 比特、估算计算层数 {compute_depth}"
            f"（>= {MPS_WIDE_QUBITS} 比特时近邻线路建议 <= {MPS_RECOMMENDED_DEPTH} 层），"
            f"超过后截断误差和运行耗时可能明显增加。"
            f"[MPS Warning] Circuit has {num_qubits} qubits and estimated computational depth "
            f"{compute_depth} (<= {MPS_RECOMMENDED_DEPTH} layers recommended for "
            f">= {MPS_WIDE_QUBITS}-qubit nearest-neighbor circuits); truncation error and runtime may increase."
        )
    if three_plus >= MPS_3Q_GATE_WARNING or (
        ent_depth > MPS_ENTANGLING_DEPTH_WARNING and non_local >= MPS_NON_LOCAL_GATE_WARNING
    ):
        msg = (
            f"【MPS 预警】估算含 {three_plus} 个三比特及以上门、{non_local} 个非近邻多比特门、"
            f"{ent_depth} 个纠缠层（触发条件：三比特及以上门 >= {MPS_3Q_GATE_WARNING}，"
            f"或纠缠层 > {MPS_ENTANGLING_DEPTH_WARNING} 且非近邻多比特门 >= {MPS_NON_LOCAL_GATE_WARNING}），"
            f"MPS 收缩耗时与截断误差可能显著增加。"
            f"[MPS Warning] Estimated {three_plus} 3+ qubit gates, {non_local} non-local multi-qubit gates, "
            f"and {ent_depth} entangling layers; MPS contraction time and truncation error may grow significantly."
        )
        if num_qubits <= MPS_FAS_RECOMMEND_MAX_QUBITS:
            prefer_fas = True
            msg = (
                f"{msg} 当前仅 {num_qubits} 比特（<= {MPS_FAS_RECOMMEND_MAX_QUBITS}），"
                f"建议优先改用全振幅模拟器（FAS-GPU / FAS-CPU / FAS-LOCAL）。"
                f"Circuit uses {num_qubits} qubits (<= {MPS_FAS_RECOMMEND_MAX_QUBITS}); "
                f"prefer full-amplitude simulators (FAS-GPU / FAS-CPU / FAS-LOCAL)."
            )
        warnings.append(msg)

    return blocks, warnings, prefer_fas


def _backend_tier(
    name: str,
    *,
    is_local: bool,
    is_simulator: bool,
    num_qubits: int,
    goal: str,
    prefer_fas: bool,
) -> int:
    if goal == "hardware":
        return 0
    if num_qubits <= 20:
        if is_local:
            return 0
        if name in _FAS_CLOUD_BACKENDS:
            return 1
        if name == "MPS":
            return 3 if prefer_fas else 2
        if name in _SAS_BACKENDS:
            return 4
        return 5 if not is_simulator else 4
    if num_qubits <= MPS_FAS_RECOMMEND_MAX_QUBITS:
        if name == "FAS-GPU":
            return 0
        if name == "FAS-CPU" or is_local:
            return 1
        if name in _SAS_BACKENDS:
            return 3
        if name == "MPS":
            return 4 if prefer_fas else 2
        return 5 if not is_simulator else 4
    if name == "SAS-GPU":
        return 0
    if name == "SAS-CPU":
        return 1
    if is_simulator:
        return 2
    return 3


def recommend_backends(
    metrics: dict[str, Any],
    backends: list[dict[str, Any]],
    *,
    cloud_configured: bool,
    primitive: str = "sampler",
    parsed_observable: Any = None,
    shots: int | None = None,
    goal: str = "auto",
    require_session: bool = False,
    amplitude_index: list[int] | None = None,
) -> dict[str, Any]:
    """Filter, rank, and annotate candidate backends using estimated circuit metrics."""
    num_qubits = metrics["num_qubits"]
    is_named, has_xy, has_pure_identity = _observable_flags(parsed_observable)
    mps_blocks, mps_warnings, prefer_fas = evaluate_mps_rules(metrics)

    ext_issues_zh: list[str] = []
    ext_issues_en: list[str] = []
    if is_named:
        ext_issues_zh.append("命名可观测量列表")
        ext_issues_en.append("named observable list")
    if has_xy:
        ext_issues_zh.append("X/Y 泡利项")
        ext_issues_en.append("X/Y Pauli terms")
    if has_pure_identity:
        ext_issues_zh.append("纯 I 单位矩阵项")
        ext_issues_en.append("pure-identity terms")

    candidates: list[tuple[tuple[int, int, int, str], dict[str, Any]]] = []
    rejected: list[dict[str, Any]] = []

    for entry in backends:
        name = str(entry.get("name", ""))
        is_local = bool(entry.get("is_local", False))
        is_simulator = bool(entry.get("is_simulator", False))
        avail_qubits = int(entry.get("available_qubits") or entry.get("max_qubits") or 0)
        pending = int(entry.get("pending_jobs", 0) or 0)
        job_modes = list(entry.get("job_mode") or [])

        reject_reasons: list[str] = []

        if goal == "offline" and not is_local:
            reject_reasons.append(
                "目标为 offline，仅允许离线本地模拟器（FAS-LOCAL）。"
                "Goal 'offline' only allows the offline local simulator (FAS-LOCAL)."
            )
        if goal == "hardware" and is_simulator:
            reject_reasons.append(
                "目标为 hardware，仅允许真实量子硬件，已排除模拟器。"
                "Goal 'hardware' only allows real quantum hardware; simulator excluded."
            )
        if goal == "exact" and not is_simulator:
            reject_reasons.append(
                "目标为 exact，已排除存在硬件噪声的真实量子设备。"
                "Goal 'exact' excludes noisy real quantum hardware."
            )
        if num_qubits > avail_qubits:
            reject_reasons.append(
                f"线路需要 {num_qubits} 个比特，超过该后端当前可用上限 {avail_qubits}。"
                f"Circuit requires {num_qubits} qubits, exceeding backend available limit {avail_qubits}."
            )
        if name == "MPS" and num_qubits < MPS_MIN_QUBITS:
            reject_reasons.append(
                f"MPS 要求比特数至少为 {MPS_MIN_QUBITS}，当前仅 {num_qubits} 个比特。"
                f"MPS requires at least {MPS_MIN_QUBITS} qubits; circuit has {num_qubits}."
            )
        if require_session and "session" not in job_modes:
            reject_reasons.append(
                f"该后端不支持独占会话（Session），当前仅支持 {job_modes}。"
                f"Backend does not support Session mode; supported modes: {job_modes}."
            )
        if shots == 0 and not (name == "MPS" and primitive == "estimator"):
            reject_reasons.append(
                "shots=0（精确期望值）仅支持 MPS 的 estimator 模式。"
                "shots=0 (exact expectation value) is only supported on MPS estimator."
            )
        if shots is not None:
            if is_local and shots > LOCAL_MAX_SHOTS:
                reject_reasons.append(
                    f"shots={shots} 超过 FAS-LOCAL 上限 {LOCAL_MAX_SHOTS}。"
                    f"shots={shots} exceeds FAS-LOCAL limit {LOCAL_MAX_SHOTS}."
                )
            elif name == "MPS" and shots > MPS_MAX_SHOTS:
                reject_reasons.append(
                    f"shots={shots} 超过 MPS 上限 {MPS_MAX_SHOTS}。"
                    f"shots={shots} exceeds MPS limit {MPS_MAX_SHOTS}."
                )
        if primitive == "estimator" and ext_issues_zh and name not in _EXTENDED_ESTIMATOR_BACKENDS:
            reject_reasons.append(
                f"可观测量包含{'、'.join(ext_issues_zh)}，{name} 仅支持非纯单位矩阵的 I/Z 可观测量"
                f"且不支持命名列表（请改用 MPS、Guoji04 或 Guoji08）。"
                f"Observable contains {', '.join(ext_issues_en)}; {name} only supports non-identity "
                f"I/Z observables and rejects named lists (use MPS, Guoji04, or Guoji08)."
            )
        if is_local:
            if metrics["has_reset"]:
                reject_reasons.append(
                    "线路包含 reset 操作，FAS-LOCAL 不支持 reset。"
                    "Circuit contains reset, which FAS-LOCAL does not support."
                )
            if metrics["has_post_measurement_ops"]:
                reject_reasons.append(
                    "同一比特在测量后存在计算门，FAS-LOCAL 不支持测量后操作。"
                    "Post-measurement gate detected on the same qubit; FAS-LOCAL does not support it."
                )
            if metrics["has_control_flow"]:
                reject_reasons.append(
                    "线路包含控制流操作（如经典条件 if），FAS-LOCAL 不支持控制流。"
                    "Circuit contains control-flow operations (e.g., classical if), unsupported by FAS-LOCAL."
                )
        if (is_local or name in _FAS_CLOUD_BACKENDS or (name in _SAS_BACKENDS and primitive == "estimator")) and not metrics["has_measurements"]:
            reject_reasons.append(
                f"线路缺少测量门（measure），{name} 要求包含测量门；请在线路末尾添加 measure 后重试。"
                f"Circuit has no measure operations; {name} requires measurements (add terminal measure instructions)."
            )
        if name in _SAS_BACKENDS and amplitude_index is None:
            reject_reasons.append(
                "SAS 单振幅模拟器要求传入单元素 amplitude_index（如 [0] 且满足 0 <= index < 2**num_qubits）。"
                "SAS single-amplitude simulator requires a single-element amplitude_index (e.g. [0])."
            )
        if name == "MPS":
            reject_reasons.extend(mps_blocks)

        if reject_reasons:
            rejected.append({"backend_name": name, "reasons": reject_reasons})
            continue

        reasons = [
            f"比特数满足要求（需要 {num_qubits}，可用 {avail_qubits}），当前排队 {pending} 个任务。"
            f"Qubits fit ({num_qubits} <= {avail_qubits}); {pending} pending job(s)."
        ]
        warnings: list[str] = []
        suggested_params: dict[str, Any] = {"backend_name": name}
        if shots is not None:
            suggested_params["shots"] = shots

        if is_local:
            reasons.append(
                "离线本地运行，无需 API Key、不消耗云端配额、同步返回结果并支持 local_seed 复现。"
                "Runs offline with no API key, zero cloud quota, synchronous results, and local_seed replay."
            )
        elif name in _FAS_CLOUD_BACKENDS:
            reasons.append(
                "云端全振幅模拟器，无 MPS 截断误差，适合中等规模或高纠缠线路。"
                "Cloud full-amplitude simulator with no MPS truncation error; suited for medium or high-entanglement circuits."
            )
        elif name in _SAS_BACKENDS:
            suggested_params["amplitude_index"] = list(amplitude_index or [])
            reasons.append(
                "云端单振幅模拟器，已提供 amplitude_index，适合只计算单个基态振幅。"
                "Cloud single-amplitude simulator; amplitude_index provided for evaluating a single basis amplitude."
            )
        elif name == "MPS":
            warnings = list(mps_warnings)
            preset = "balanced" if warnings else "fast"
            suggested_params["simulator_config"] = {"preset": preset, "runtime": {"num_gpus": 1}}
            reasons.append(
                f"云端 MPS 模拟器（支持 {MPS_MIN_QUBITS}–{avail_qubits} 比特）；"
                f"建议先使用 preset='{preset}'，如需更高精度可改为 accurate 或 expert。"
                f"Cloud MPS simulator ({MPS_MIN_QUBITS}-{avail_qubits} qubits); "
                f"suggested preset='{preset}' (raise to accurate/expert for higher precision)."
            )
            if shots == 0:
                reasons.append(
                    "支持 estimator 模式 shots=0 精确期望值计算。"
                    "Supports shots=0 exact expectation values in estimator mode."
                )
            if prefer_fas:
                reasons.append(
                    f"因触发高纠缠/三比特及以上门预警且比特数 <= {MPS_FAS_RECOMMEND_MAX_QUBITS}，"
                    f"已将 MPS 排序下调至全振幅模拟器之后。"
                    f"Demoted below full-amplitude simulators due to the entanglement/3+-qubit-gate warning "
                    f"at <= {MPS_FAS_RECOMMEND_MAX_QUBITS} qubits."
                )
        elif not is_simulator:
            reasons.append(
                "真实量子硬件，提交前建议先调用 transpile_circuit 检查映射后的门数、深度与比特布局。"
                "Real quantum hardware; call transpile_circuit before submission to inspect routed gate count, depth, and layout."
            )

        tier = _backend_tier(
            name,
            is_local=is_local,
            is_simulator=is_simulator,
            num_qubits=num_qubits,
            goal=goal,
            prefer_fas=prefer_fas,
        )
        item = {
            "backend_name": name,
            "is_local": is_local,
            "is_simulator": is_simulator,
            "pending_jobs": pending,
            "reasons": reasons,
            "warnings": warnings,
            "suggested_params": suggested_params,
        }
        candidates.append(((tier, 1 if warnings else 0, pending, name), item))

    candidates.sort(key=lambda pair: pair[0])
    ranked = [item for _, item in candidates]
    recommended = ranked[0] if ranked else None
    needs_confirmation = (
        recommended is None
        or not recommended["is_simulator"]
        or bool(recommended["warnings"])
    )

    result: dict[str, Any] = {
        "estimate_note": (
            "指标基于转译前的原始 OpenQASM 2.0 估算，与最终提交编译后的门数和深度可能存在差异。"
            "Metrics are estimated from source OpenQASM 2.0 before transpilation and may differ from compiled submission counts."
        ),
        "cloud_configured": cloud_configured,
        "circuit_metrics": metrics,
        "recommended": recommended,
        "candidates": ranked,
        "rejected": rejected,
        "needs_user_confirmation": needs_confirmation,
    }
    if not cloud_configured:
        result["note"] = (
            "当前未配置云账号，仅评估了离线本地模拟器 FAS-LOCAL；请设置 GJQ_API_KEY 或调用 configure_account 后再评估云端后端。"
            "Cloud account is not configured; only offline FAS-LOCAL was evaluated. "
            "Set GJQ_API_KEY or call configure_account to include cloud backends."
        )
    return result
