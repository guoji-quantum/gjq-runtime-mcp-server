# Changelog

## 目录 Content
+ 0.2.0 - [中文](#020-中文) | [English](#020-english)
+ [Previous releases: 0.1.0](Changelog%20v0.1.0.md)

<a id="020-中文"></a>
## [0.2.0] - 2026-12-18

#### 🚀 架构重构与 SDK 升级
全面适配 `gjq-client 0.2.4`（`Python >= 3.12`、`Qiskit 2.3.0`），重构为 `config` / `circuits` / `store` / `runtime` / `server` 模块化架构，并将对外接口收敛为 **13 个工具 + 3 类资源**。

#### ✨ 新增特性
- **离线本地模拟器 `FAS-LOCAL`**：无需 API Key 与网络即可运行，支持 `local_seed` 复现、`local_engine` 选择（`auto` / `aer` / `statevector`）与同步结果返回，不占用云端提交配额。
- **MPS 模拟器支持**：支持 `fast` / `balanced` / `accurate` / `expert`（`max_bond_dimension` ∈ `[2, 1024]`）配置、整数 `counts` + `probabilities` 返回、MPS Estimator `shots=0` 与无测量线路。
- **扩展 Estimator 观测量**：支持 Pauli 字符串、Pauli-系数对列表以及 `MPS`/`Guoji04`/`Guoji08` 具名观测量列表；适配 `Estimator.run(observable=...)` 新签名。
- **Session 全生命周期工具**：独立保留 `list_sessions`，新增 `create_session(max_time_seconds=...)`、`get_session(include_jobs=...)` 与 `close_session`；Session 内单个作业可直接用 `job_id`（即 `instanceId`）通过 `get_job` 查询。
- **后端筛选、聚合查询与预转译**：`list_backends` 支持 `min_qubits`/`simulator`/`session_capable`/`least_busy_first` 并统一补齐 `pending_jobs`；`get_backend_info` 合并状态、配置与可选校准属性；新增 `transpile_circuit` 本地预转译。
- **进程内作业追踪与安全 stdio**：缓存本进程提交的 `RuntimeJob` 以返回完整解析结果（`result_source: "tracked_job"`），外部历史作业回退原始云端响应（`result_source: "cloud_raw"`）；支持 `wait=True` 有界等待及超时状态恢复，并线程安全地屏蔽 SDK `print()` 输出以避免破坏 MCP stdio 帧。
- **MCP 资源**：新增 `gjq://guide`、`circuits://list`、`circuits://bell-state-no-measure`、`circuits://mps-ghz-10`。

#### 🛠 破坏性变更与口径统一（相较于 v0.1.0）
- 最低 Python 版本升至 `>=3.12`，依赖升级至 `gjq-client>=0.2.4,<0.3` 与 `qiskit>=2.3.0,<3`。
- 统一对外口径为 **`job`**（`list_jobs`、`get_job`、`job_id`、`job_status`），全局工具返回外层改为 **`{"ok": true | false, ...}`** 以避免与业务状态及未配置账号状态混淆。
- 移除 `gjq://status` 资源，由 `get_account_info` 统一返回服务/SDK 版本、云账号状态（含 `api_key_url` 与未配置时的 `next_step`）、`local_simulator` 能力与 `cloud_quota`（不再暴露内部缓存计数）。
- 参数命名防误用：电路参数明确为 `qasm2`（移除 OpenQASM 3.0 兼容分支）、`local_seed`、`wait_timeout`、`max_time_seconds`；返回值 `circuit_type` 改为 `primitive`；环境变量优先读取 `GJQ_MAX_CLOUD_SUBMISSIONS`（向下兼容 `GJQ_MAX_SUBMISSIONS_PER_SESSION`）。
- 移除无效的 `channel="local"` 说明，且未暴露 `GJQ-Client` 尚未充分验证的 PQC 实验性传输参数。

---

<a id="020-english"></a>
## [0.2.0] - 2026-12-18

#### 🚀 Architecture Redesign & SDK Upgrade
Fully updated for `gjq-client 0.2.4` (`Python >= 3.12`, `Qiskit 2.3.0`) with a modular `config` / `circuits` / `store` / `runtime` / `server` architecture and a streamlined **13-tool + 3-resource** MCP surface.

#### ✨ Features
- **Offline `FAS-LOCAL` simulator**: Zero-config local CPU execution with `local_seed` replay, `local_engine` selection (`auto` / `aer` / `statevector`), immediate results, and zero cloud quota consumption.
- **MPS simulator support**: Presets (`fast` / `balanced` / `accurate`) and `expert` mode (`max_bond_dimension` in `[2, 1024]`), integer `counts` + `probabilities`, MPS Estimator `shots=0`, and measurement-free circuits.
- **Expanded Estimator observables**: Pauli strings, `[pauli, coeff]` pair lists, and named observable lists (`MPS`, `Guoji04`, `Guoji08`), updated for `Estimator.run(observable=...)`.
- **Full Session lifecycle**: Independent `list_sessions`, plus `create_session(max_time_seconds=...)`, `get_session(include_jobs=...)`, and `close_session`. Individual Session jobs can be queried directly via `get_job(job_id)`.
- **Backend filtering, combined inspection & pre-flight transpilation**: `list_backends` supports `min_qubits`, `simulator`, `session_capable`, and `least_busy_first` with normalized `pending_jobs`; `get_backend_info` combines status, configuration, and optional calibration properties; added `transpile_circuit`.
- **Process-scoped job tracking & stdio safety**: Retains `RuntimeJob` handles for decoded results (`result_source: "tracked_job"`), falls back to raw cloud payloads (`result_source: "cloud_raw"`), adds bounded `wait=True` with timeout recovery, and thread-safely suppresses SDK `print()` output to protect MCP stdio framing.
- **MCP resources**: Added `gjq://guide`, `circuits://list`, `circuits://bell-state-no-measure`, and `circuits://mps-ghz-10`.

#### 🛠 Breaking Changes & Naming Alignment (vs. v0.1.0)
- Raised minimum Python to `>=3.12` and bumped dependencies to `gjq-client>=0.2.4,<0.3` and `qiskit>=2.3.0,<3`.
- Standardized terminology to **`job`** (`list_jobs`, `get_job`, `job_id`, `job_status`) and switched the top-level tool response envelope to **`{"ok": true | false, ...}`**.
- Removed `gjq://status` in favor of `get_account_info` returning service/SDK versions, cloud account info (with `api_key_url` and `next_step` when unconfigured), `local_simulator`, and `cloud_quota` (omitting internal cache counts).
- Clarified parameter names: `qasm2` (OpenQASM 2.0 only), `local_seed`, `wait_timeout`, `max_time_seconds`; renamed response `circuit_type` to `primitive`; added `GJQ_MAX_CLOUD_SUBMISSIONS` (with fallback to `GJQ_MAX_SUBMISSIONS_PER_SESSION`).
- Removed invalid `channel="local"` references and did not expose unverified PQC transport options.
