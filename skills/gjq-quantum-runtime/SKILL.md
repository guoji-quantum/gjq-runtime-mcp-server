---
name: gjq-quantum-runtime
description: Run quantum circuits on the GuoJi / CETC-ICQ Quantum Cloud Platform and offline FAS-LOCAL simulator through the gjq-runtime MCP server (gjq-client 0.2.4). Use when the user wants to list quantum backends, transpile OpenQASM 2.0 circuits, run local or cloud sampling/estimation jobs, manage Sessions, or inspect job status and results via gjq MCP tools.
---

# GJQ Quantum Runtime (v0.2.0 / gjq-client 0.2.4)

Drive the GuoJi / CETC-ICQ Quantum Cloud Platform and offline `FAS-LOCAL` simulator via the `gjq-runtime` MCP server.

## Quick Decision Rules

1. **All circuits use OpenQASM 2.0** (parameter name: `qasm2`).
2. **Every tool returns `{"ok": true | false, ...}`**.
   - On `get_account_info()`, `ok: true` means the lookup succeeded — always check `account.configured` to know whether a cloud API key is configured. If not, direct the user to `account.api_key_url` (`https://www.tiangongqs.com/cloud/circuit`) and `configure_account`, or run offline on `FAS-LOCAL`.
3. **Prototype locally first with `FAS-LOCAL`** (<= 20 qubits, 1..100000 shots):
   - Works completely offline with **no API key** and consumes **zero cloud quota**.
   - Completes synchronously and returns `result.counts` + `result.seed` immediately.
   - Pass `local_seed` for deterministic replay; `local_engine` can be `"auto"`, `"aer"` (requires `gjq-client[aer]`), or `"statevector"`. Do **not** pass `local_seed` or `local_engine` to cloud backends.
4. **Run `recommend_backend` before submitting unspecified or complex circuits** (especially to `MPS` or cloud backends):
   - 当用户未指定后端，或准备向云端 / `MPS` 提交较复杂线路时，先调用只读工具 `recommend_backend(qasm2=..., primitive=..., observable=..., shots=..., goal=...)` 获取原始 QASM 估算指标、硬约束过滤结果、MPS 预警与实时排队排序。
   - 若返回 `needs_user_confirmation: true`（首选为真机、触发 MPS 预警或无可用后端），**先向用户说明原因与备选后端，确认后再调用 `run_sampler` / `run_estimator`**。
   - 切勿在用户已显式指定 `backend_name` 时静默替换为其他后端。
5. **Use `transpile_circuit` before submitting to real hardware** (`Guoji04`, `Guoji08`, `Baihua`) to inspect depth, gate counts, and final qubit layout without spending cloud quota.
6. **Read `gjq://guide`** whenever you need exact MPS presets, expert bounds, MPS workload guardrails, or backend constraints.

## Tool Map (14 tools)

| Category | Tools |
|----------|-------|
| Account & Runtime | `configure_account`, `get_account_info` |
| Backends & Transpile | `list_backends`, `get_backend_info`, `recommend_backend`, `transpile_circuit` |
| Execution | `run_sampler`, `run_estimator` |
| Jobs | `list_jobs`, `get_job` |
| Sessions | `list_sessions`, `create_session`, `get_session`, `close_session` |

## Backend Rules (gjq-client 0.2.4)

- **`FAS-LOCAL`** (offline CPU statevector):
  - `<= 20` qubits, `1..100000` shots; requires measurements; rejects `reset`, post-measurement operations, `ControlFlowOp`, Sessions, `simulator_config`, and `amplitude_index`.
  - Estimator accepts non-identity I/Z observables as Pauli strings (`"ZZ"`) or `[pauli, coeff]` pair lists (rejects X/Y, pure `"II"`, and named observable lists).
- **`FAS-CPU` / `FAS-GPU`** (cloud full-amplitude simulators):
  - Require measurements; Estimator supports non-identity I/Z observables only.
- **`SAS-CPU` / `SAS-GPU`** (single-amplitude simulators):
  - Require single-element `amplitude_index`, e.g. `[0]` (`0 <= index < 2**num_qubits`).
- **`MPS`** (cloud Matrix Product State simulator, `2..1000` qubits):
  - Requires `simulator_config`, e.g. `{"preset": "fast", "runtime": {"num_gpus": 1}}` (presets: `fast`, `balanced`, `accurate`, `expert`).
  - `expert` mode enforces `mps.max_bond_dimension` in `[2, 1024]`, `runtime.num_gpus` in `[1, 2]`, `dtype` in `["complex64", "complex128"]`, `svd.algorithm` in `["gesvd", "gesvdp", "gesvdj"]`.
  - Sampler requires positive `shots` and returns integer `counts` plus `probabilities`.
  - Estimator supports **`shots=0`** (exact expectation), circuits **without** `measure`, multi-qubit X/Y/Z Pauli sums, identity terms, and named observable lists.
- **`Guoji04` / `Guoji08`** (superconducting QPUs):
  - Estimator supports positive `shots`, multi-qubit X/Y/Z Pauli sums, identity terms, and named observable lists, and automatically normalizes terminal measurements.
- **`Baihua`** (superconducting QPU):
  - Transpile before submission (`transpile=True` default); Estimator supports I/Z observables.

## Observable Formats (`run_estimator`)

1. **Pauli string**: `"ZZ"`
2. **Pauli-coefficient pair list**: `[["ZZ", 0.5], ["XI", 0.8]]` (submitted as one aggregate Hamiltonian named `"observable"` on `MPS`/`Guoji04`/`Guoji08`)
3. **Named observable list** (`MPS`, `Guoji04`, `Guoji08` only):
   ```json
   [
     {
       "name": "energy",
       "terms": [
         {"coeff": 0.5, "pauli": "ZZ", "qubits": [0, 1]},
         {"coeff": 0.8, "pauli": "X", "qubits": [1]}
       ]
     }
   ]
   ```

## Workflows

### Offline Bell State on `FAS-LOCAL`
1. `run_sampler(qasm2=..., backend_name="FAS-LOCAL", shots=1024, local_seed=42)` -> returns `job_id`, `job_status: "DONE"`, and `result.counts` + `result.seed` immediately.
2. Call `get_job(job_id, include_log=True)` to inspect the engine (`qiskit-aer` or `StatevectorSampler`) and seed.

### Cloud Job (Standalone or Wait)
1. Check `get_account_info()` and `list_backends(least_busy_first=True)` (with optional `min_qubits`, `simulator`, `session_capable`).
2. Inspect details via `get_backend_info(backend_name, include_properties=True)` if needed.
3. Submit with `run_sampler(...)` or `run_estimator(...)`:
   - For fast simulators (`FAS-CPU`, `MPS`), pass `wait=True, wait_timeout=60` to retrieve decoded results in one call.
   - For queued QPUs, keep `wait=False` (default), capture `job_id`, and poll with `get_job(job_id, include_result=False)` (or `include_result=True` to get results as soon as `DONE`).
   - If `wait=True` times out, the response includes `job_id` and `timed_out=True` — reuse the same `job_id` rather than resubmitting.

### Exclusive Cloud Session
1. Find eligible backends via `list_backends(session_capable=True)`.
2. `create_session(backend_name="MPS", max_time_seconds=1800)` -> capture `session_id`.
3. Submit jobs with `run_sampler(qasm2=..., session_id=session_id, ...)` or `run_estimator(..., session_id=session_id, ...)`.
4. Inspect with `get_session(session_id, include_jobs=True)` and query any individual job via `get_job(job_id)`.
5. Always call `close_session(session_id)` when finished (stops new jobs, cancels queued jobs, lets running jobs finish).

## Resources

- `gjq://guide`, `circuits://list`
- `circuits://bell-state`, `circuits://bell-state-no-measure`, `circuits://ghz-state`, `circuits://superposition`, `circuits://random`, `circuits://mps-ghz-10`
