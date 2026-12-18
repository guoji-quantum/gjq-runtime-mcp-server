"""OpenQASM parsing, observable normalization, circuit inspection, and examples."""

from __future__ import annotations

from copy import deepcopy
from math import isfinite
from typing import Any

from qiskit import QuantumCircuit, qasm2
from qiskit.circuit import ControlFlowOp
from qiskit.quantum_info import SparsePauliOp

# ==========================================================================
# Example circuits (OpenQASM 2.0)
# ==========================================================================

BELL_STATE = """OPENQASM 2.0;
include "qelib1.inc";
qreg q[2];
creg c[2];
h q[0];
cx q[0],q[1];
measure q[0] -> c[0];
measure q[1] -> c[1];
"""

BELL_STATE_NO_MEASURE = """OPENQASM 2.0;
include "qelib1.inc";
qreg q[2];
h q[0];
cx q[0],q[1];
"""

GHZ_STATE = """OPENQASM 2.0;
include "qelib1.inc";
qreg q[3];
creg c[3];
h q[0];
cx q[0],q[1];
cx q[1],q[2];
measure q[0] -> c[0];
measure q[1] -> c[1];
measure q[2] -> c[2];
"""

SUPERPOSITION = """OPENQASM 2.0;
include "qelib1.inc";
qreg q[1];
creg c[1];
h q[0];
measure q[0] -> c[0];
"""

RANDOM = """OPENQASM 2.0;
include "qelib1.inc";
qreg q[4];
creg c[4];
h q[0];
h q[1];
h q[2];
h q[3];
measure q[0] -> c[0];
measure q[1] -> c[1];
measure q[2] -> c[2];
measure q[3] -> c[3];
"""

MPS_GHZ_10 = """OPENQASM 2.0;
include "qelib1.inc";
qreg q[10];
creg c[10];
h q[0];
cx q[0],q[1];
cx q[1],q[2];
cx q[2],q[3];
cx q[3],q[4];
cx q[4],q[5];
cx q[5],q[6];
cx q[6],q[7];
cx q[7],q[8];
cx q[8],q[9];
measure q[0] -> c[0];
measure q[1] -> c[1];
measure q[2] -> c[2];
measure q[3] -> c[3];
measure q[4] -> c[4];
measure q[5] -> c[5];
measure q[6] -> c[6];
measure q[7] -> c[7];
measure q[8] -> c[8];
measure q[9] -> c[9];
"""

EXAMPLES: dict[str, str] = {
    "bell-state": BELL_STATE,
    "bell-state-no-measure": BELL_STATE_NO_MEASURE,
    "ghz-state": GHZ_STATE,
    "superposition": SUPERPOSITION,
    "random": RANDOM,
    "mps-ghz-10": MPS_GHZ_10,
}

EXAMPLE_CATALOG: list[dict[str, Any]] = [
    {
        "name": "bell-state",
        "uri": "circuits://bell-state",
        "num_qubits": 2,
        "has_measurements": True,
        "description": "2-qubit Bell state (|00> + |11>)/sqrt(2) with terminal measurements. Suitable for sampling and I/Z estimation on FAS-LOCAL, FAS-CPU/GPU, MPS, and hardware.",
    },
    {
        "name": "bell-state-no-measure",
        "uri": "circuits://bell-state-no-measure",
        "num_qubits": 2,
        "has_measurements": False,
        "description": "2-qubit Bell state without measurements. Ready for MPS Estimator (including shots=0) and Guoji04/Guoji08 Estimator (which auto-prepares terminal measurements).",
    },
    {
        "name": "ghz-state",
        "uri": "circuits://ghz-state",
        "num_qubits": 3,
        "has_measurements": True,
        "description": "3-qubit GHZ state (|000> + |111>)/sqrt(2) with measurements.",
    },
    {
        "name": "superposition",
        "uri": "circuits://superposition",
        "num_qubits": 1,
        "has_measurements": True,
        "description": "1-qubit Hadamard superposition. Note: MPS requires >= 2 qubits.",
    },
    {
        "name": "random",
        "uri": "circuits://random",
        "num_qubits": 4,
        "has_measurements": True,
        "description": "4-qubit uniform superposition across 16 computational basis states.",
    },
    {
        "name": "mps-ghz-10",
        "uri": "circuits://mps-ghz-10",
        "num_qubits": 10,
        "has_measurements": True,
        "description": "10-qubit nearest-neighbor GHZ state ideal for testing MPS or FAS-LOCAL.",
    },
]


# ==========================================================================
# QASM parsing (OpenQASM 2.0)
# ==========================================================================


def parse_qasm(qasm2_source: str) -> QuantumCircuit:
    """Parse an OpenQASM 2.0 string into a Qiskit QuantumCircuit."""
    if not isinstance(qasm2_source, str) or not qasm2_source.strip():
        raise ValueError("qasm2 must be a non-empty OpenQASM 2.0 string.")

    text = qasm2_source.strip()
    try:
        # Empty include_path blocks reading arbitrary local files while keeping built-in qelib1.inc.
        return qasm2.loads(
            text,
            include_path=(),
            custom_instructions=qasm2.LEGACY_CUSTOM_INSTRUCTIONS,
        )
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Failed to parse circuit as OpenQASM 2.0: {exc}") from exc


# ==========================================================================
# Observable parsing
# ==========================================================================


def _coerce_real_coeff(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("Observable coefficient must be a finite real number, not bool.")
    if isinstance(value, (int, float)):
        coeff = float(value)
    elif isinstance(value, complex):
        if value.imag != 0:
            raise ValueError("Observable coefficient must be real (non-zero imaginary part).")
        coeff = float(value.real)
    else:
        raise ValueError(
            f"Observable coefficient must be a finite real number, got {type(value).__name__}."
        )
    if not isfinite(coeff):
        raise ValueError("Observable coefficient must be finite.")
    return coeff


def _validate_pauli_label(label: Any) -> str:
    if not isinstance(label, str) or not label.strip():
        raise ValueError("Pauli label must be a non-empty string containing I, X, Y, Z.")
    cleaned = label.strip().upper()
    if set(cleaned) - {"I", "X", "Y", "Z"}:
        raise ValueError(f"Invalid Pauli label {label!r}; allowed characters are I, X, Y, Z.")
    return cleaned


def parse_observable(observable: Any) -> SparsePauliOp | list[dict[str, Any]]:
    """Normalize MCP tool observable inputs for ``gjq_client.Estimator.run``.

    Accepted formats:
    1. Pauli string, e.g. ``"ZZ"`` -> ``SparsePauliOp("ZZ")``
    2. Pauli-coefficient pair list, e.g. ``[["ZZ", 0.5], ["XI", 0.8]]`` -> ``SparsePauliOp``
    3. Named observable list (for ``MPS``, ``Guoji04``, ``Guoji08``), e.g.
       ``[{"name": "energy", "terms": [{"coeff": 0.5, "pauli": "ZZ", "qubits": [0, 1]}]}]``
    """
    if isinstance(observable, str):
        return SparsePauliOp(_validate_pauli_label(observable))

    if not isinstance(observable, list) or not observable:
        raise ValueError(
            "observable must be a Pauli string (e.g. 'ZZ'), a non-empty list of "
            "[pauli, coeff] pairs (e.g. [['ZZ', 0.5], ['XI', 0.8]]), or a non-empty "
            "list of named observable dicts ([{'name': ..., 'terms': [...]}])."
        )

    if all(isinstance(item, dict) for item in observable):
        normalized: list[dict[str, Any]] = []
        for entry in observable:
            if set(entry.keys()) != {"name", "terms"}:
                raise ValueError(
                    "Each named observable must have exact keys ['name', 'terms']."
                )
            name = entry["name"]
            terms = entry["terms"]
            if not isinstance(name, str) or not name:
                raise ValueError("Named observable 'name' must be a non-empty string.")
            if not isinstance(terms, list) or not terms:
                raise ValueError(
                    f"Named observable {name!r} 'terms' must be a non-empty list."
                )
            norm_terms: list[dict[str, Any]] = []
            for term in terms:
                if not isinstance(term, dict) or set(term.keys()) != {"coeff", "pauli", "qubits"}:
                    raise ValueError(
                        "Each term in a named observable must be a dict with keys "
                        "['coeff', 'pauli', 'qubits']."
                    )
                coeff = _coerce_real_coeff(term["coeff"])
                pauli = _validate_pauli_label(term["pauli"])
                qubits = term["qubits"]
                if not isinstance(qubits, list) or any(type(q) is not int for q in qubits):
                    raise ValueError("Named observable term 'qubits' must be a list of ints.")
                norm_terms.append({"coeff": coeff, "pauli": pauli, "qubits": list(qubits)})
            normalized.append({"name": name, "terms": norm_terms})
        return deepcopy(normalized)

    pairs: list[tuple[str, float]] = []
    for item in observable:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError(
                "Pair-list observable entries must be [pauli_string, real_coeff] pairs."
            )
        label = _validate_pauli_label(item[0])
        coeff = _coerce_real_coeff(item[1])
        pairs.append((label, coeff))
    return SparsePauliOp.from_list(pairs)


# ==========================================================================
# Circuit inspection
# ==========================================================================


def summarize_circuit(circuit: QuantumCircuit) -> dict[str, Any]:
    """Return JSON-friendly structural metadata for a Qiskit QuantumCircuit."""
    ops = {str(name): int(count) for name, count in circuit.count_ops().items()}
    summary: dict[str, Any] = {
        "num_qubits": int(circuit.num_qubits),
        "num_clbits": int(circuit.num_clbits),
        "depth": int(circuit.depth()),
        "size": int(circuit.size()),
        "ops": ops,
        "has_measurements": "measure" in ops,
        "unbound_parameters": sorted(param.name for param in circuit.parameters),
    }
    layout = getattr(circuit, "layout", None)
    final_index_layout = getattr(layout, "final_index_layout", None)
    if callable(final_index_layout):
        mapping = final_index_layout()
        if mapping is not None:
            summary["final_index_layout"] = [int(i) for i in mapping]
    return summary


_NON_COMPUTE_OPS = frozenset({"measure", "barrier", "delay"})


def analyze_circuit(circuit: QuantumCircuit) -> dict[str, Any]:
    """Return structural and workload metrics from a single pass over ``circuit``.

    shortcut: counts source-circuit instructions rather than compiled MPS steps;
    switch to a public SDK preflight inspector when exact compiled counts are needed.
    """
    qubit_index = {qubit: idx for idx, qubit in enumerate(circuit.qubits)}
    qubit_layer = [0] * circuit.num_qubits
    entangling_layers: set[int] = set()
    measured: set[int] = set()

    gate_count = 0
    two_qubit_gates = 0
    three_plus_qubit_gates = 0
    non_local_gates = 0
    has_reset = False
    has_post_measurement_ops = False
    has_control_flow = False

    for inst in circuit.data:
        op = inst.operation
        name = op.name
        q_indices = [qubit_index[q] for q in inst.qubits]
        if isinstance(op, ControlFlowOp):
            has_control_flow = True
        if name == "measure":
            measured.update(q_indices)
            continue
        if name in _NON_COMPUTE_OPS:
            continue
        if name == "reset":
            has_reset = True
        if any(idx in measured for idx in q_indices):
            has_post_measurement_ops = True
        gate_count += 1
        if q_indices:
            layer = max(qubit_layer[idx] for idx in q_indices) + 1
            for idx in q_indices:
                qubit_layer[idx] = layer
            if len(q_indices) >= 2:
                entangling_layers.add(layer)
                if len(q_indices) == 2:
                    two_qubit_gates += 1
                else:
                    three_plus_qubit_gates += 1
                if max(q_indices) - min(q_indices) > 1:
                    non_local_gates += 1

    return {
        **summarize_circuit(circuit),
        "gate_count": gate_count,
        "two_qubit_gates": two_qubit_gates,
        "three_plus_qubit_gates": three_plus_qubit_gates,
        "non_local_gates": non_local_gates,
        "compute_depth": max(qubit_layer, default=0),
        "entangling_depth": len(entangling_layers),
        "has_reset": has_reset,
        "has_post_measurement_ops": has_post_measurement_ops,
        "has_control_flow": has_control_flow,
    }
