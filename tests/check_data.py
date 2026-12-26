"""Made-up records for ``qivot check`` tests (M2a, ADR 0013). No IBM data.

The device ``ibm_example`` does not exist. Its snapshot payload has the shape of an IBM
``BackendProperties`` document so that the IBM reader can read it, with invented values and
dates. The footprint run is synthetic: its transpiled OpenQASM 3 is written by hand, so no
transpiler runs.
"""

import copy
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from conftest import circuit_summary, make_run
from qivot.adapters.qiskit_ibm.adapter_ids import PROVIDER_ID
from qivot.adapters.qiskit_ibm.calibration import extract_measurements
from qivot.core.hashing import hash_json
from qivot.domain.backend import Backend, BackendSnapshot, SnapshotSource
from qivot.domain.circuit import CompilationRecord, CompileConfig, CompilerInfo
from qivot.domain.run import Run
from qivot.domain.snapshot import CalibrationSnapshot, SnapshotCapture
from qivot.storage.snapshots import SqliteSnapshotRepository
from qivot.storage.sqlite import SqliteRunRepository

DEVICE = "ibm_example"
RUN_ID = "01JEXAMPLEF00T000000000001"
OTHER_DEVICE_RUN_ID = "01JEXAMPLEF00T000000000002"
NO_FOOTPRINT_RUN_ID = "01JEXAMPLEF00T000000000003"
MISSING_RUN_ID = "01JEXAMPLEF00T000000000009"
SNAPSHOT_ID = "01JEXAMPLESNAP000000000001"
LIVE_AT = datetime(2027, 1, 12, 6, 55, tzinfo=UTC)
AS_OF = datetime(2027, 1, 12, 7, 0, tzinfo=UTC)
AS_OF_TEXT = "2027-01-12T07:00:00Z"
CALIBRATED_AT = datetime(2027, 1, 12, 5, 0, tzinfo=UTC)

QASM = """OPENQASM 3.0;
include "stdgates.inc";
bit[3] c;
rz(pi/2) $0;
sx $0;
sx $1;
cz $0, $1;
cz $1, $2;
c[0] = measure $0;
c[1] = measure $1;
c[2] = measure $2;
"""
"""Footprint: qubits 0, 1, 2; cz(0,1), cz(1,2), sx(0), sx(1), rz(0), measure on each."""


def _date(value: datetime) -> dict[str, str]:
    return {"$datetime": value.isoformat()}


def _param(name: str, value: Any, unit: str, at: datetime) -> dict[str, Any]:
    return {"date": _date(at), "name": name, "unit": unit, "value": value}


def properties() -> dict[str, Any]:
    """Made-up values: T1 at 120, 95 and 140 us; cz gate_error 0.004 and 0.006."""
    day = datetime(2027, 1, 11, 22, 0, tzinfo=UTC)
    t1 = (120.0, 95.0, 140.0)
    t2 = (80.0, 60.0, 100.0)
    readout = (0.012, 0.018, 0.009)
    qubits = [
        [
            _param("T1", t1[q], "us", day - timedelta(hours=q)),
            _param("T2", t2[q], "us", day - timedelta(hours=q)),
            _param("readout_error", readout[q], "", CALIBRATED_AT - timedelta(minutes=30)),
            _param("readout_length", 1560, "ns", CALIBRATED_AT),
        ]
        for q in range(3)
    ]
    gates: list[dict[str, Any]] = []
    for q in range(3):
        for gate, error in (("sx", 0.0002 + q * 0.0001), ("rz", 0)):
            gates.append(
                {
                    "gate": gate,
                    "name": f"{gate}{q}",
                    "qubits": [q],
                    "parameters": [
                        _param("gate_error", error, "", CALIBRATED_AT - timedelta(hours=2)),
                        _param("gate_length", 32 if gate == "sx" else 0, "ns", CALIBRATED_AT),
                    ],
                }
            )
        gates.append(
            {
                "gate": "measure",
                "name": f"measure{q}",
                "qubits": [q],
                "parameters": [_param("gate_error", 0.01, "", CALIBRATED_AT)],
            }
        )
    for pair, error in (((0, 1), 0.004), ((1, 0), 0.004), ((1, 2), 0.006), ((2, 1), 0.006)):
        gates.append(
            {
                "gate": "cz",
                "name": f"cz{pair[0]}_{pair[1]}",
                "qubits": list(pair),
                "parameters": [
                    _param("gate_error", error, "", CALIBRATED_AT - timedelta(hours=3)),
                    _param("gate_length", 68, "ns", CALIBRATED_AT),
                ],
            }
        )
    return {
        "backend_name": DEVICE,
        "backend_version": "1.0.0",
        "gates": gates,
        "general": [],
        "last_update_date": _date(CALIBRATED_AT),
        "qubits": qubits,
    }


def configuration() -> dict[str, Any]:
    return {
        "backend_name": DEVICE,
        "basis_gates": ["cz", "id", "rz", "sx", "x"],
        "coupling_map": [[0, 1], [1, 0], [1, 2], [2, 1]],
        "n_qubits": 3,
        "supported_instructions": ["cz", "id", "rz", "sx", "x", "measure", "reset", "delay"],
    }


Edit = Callable[[dict[str, Any]], None]


def qubit_param(p: dict[str, Any], qubit: int, name: str) -> dict[str, Any]:
    (entry,) = [e for e in p["qubits"][qubit] if e["name"] == name]
    assert isinstance(entry, dict)
    return entry


def gate_param(p: dict[str, Any], gate: str, qubits: list[int], name: str) -> dict[str, Any]:
    (g,) = [g for g in p["gates"] if g["gate"] == gate and g["qubits"] == qubits]
    (entry,) = [e for e in g["parameters"] if e["name"] == name]
    assert isinstance(entry, dict)
    return entry


def snapshot(
    snapshot_id: str = SNAPSHOT_ID,
    *edits: Edit,
    captured_at: datetime = LIVE_AT,
    calibrated_at: datetime = CALIBRATED_AT,
    source: SnapshotSource = SnapshotSource.LIVE_CALIBRATION,
    device: str = DEVICE,
) -> CalibrationSnapshot:
    props = properties()
    props["backend_name"] = device
    props["last_update_date"] = _date(calibrated_at)
    for edit in edits:
        edit(props)
    raw: dict[str, Any] = {"properties": props}
    if source is not SnapshotSource.HISTORICAL_LOOKUP:
        raw["configuration"] = {**configuration(), "backend_name": device}
    raw = copy.deepcopy(raw)
    capture_options: dict[str, Any] = {"refresh": True}
    return CalibrationSnapshot(
        snapshot_id=snapshot_id,
        content_hash=hash_json(
            {
                "provider": PROVIDER_ID,
                "backend_name": device,
                "capture_options": capture_options,
                "provider_raw": raw,
            }
        ),
        provider=PROVIDER_ID,
        backend_name=device,
        backend_version="1.0.0",
        source=source,
        captured_at=captured_at,
        calibrated_at=calibrated_at,
        capture_options=capture_options,
        extraction_method="qiskit_ibm.properties",
        extraction_method_version="1",
        redactions=[],
        environment={"qiskit-ibm-runtime": "0.0.0-example"},
        provider_raw=raw,
    )


def live(snapshot_id: str, at: datetime, capture_id: str | None = None) -> SnapshotCapture:
    return SnapshotCapture(
        capture_id=capture_id or f"CAP-{snapshot_id}-{at:%Y%m%d%H%M%S}",
        snapshot_id=snapshot_id,
        captured_at=at,
    )


def lookup(snapshot_id: str, at: datetime, requested: datetime) -> SnapshotCapture:
    return SnapshotCapture(
        capture_id=f"LOOKUP-{snapshot_id}-{at:%Y%m%d%H%M%S}",
        snapshot_id=snapshot_id,
        captured_at=at,
        method="historical_lookup",
        requested_before=requested,
    )


def run(
    run_id: str = RUN_ID,
    *,
    backend: str = DEVICE,
    qasm: str | None = QASM,
    provider: str = PROVIDER_ID,
) -> Run:
    config = CompileConfig(optimization_level=2, seed_transpiler=7)
    output = circuit_summary(num_qubits=3).model_copy(update={"qasm3": qasm})
    return make_run(
        run_id,
        backend=Backend(
            provider=provider, name=backend, version="1", num_qubits=3, is_simulator=False
        ),
        backend_snapshot=BackendSnapshot(
            source=SnapshotSource.LIVE_CALIBRATION,
            captured_at=LIVE_AT - timedelta(days=1),
            calibrated_at=CALIBRATED_AT - timedelta(days=1),
            basis_gates=["cz", "rz", "sx"],
            coupling_edges=[(0, 1), (1, 0), (1, 2), (2, 1)],
            provider_raw={},
        ),
        compilation=CompilationRecord(
            compiler=CompilerInfo(name="example-compiler", version="0"),
            config=config,
            config_hash=hash_json(config),
            output=output,
            duration_ms=1.0,
        ),
    )


def save_snapshot(home: Path, snap: CalibrationSnapshot, *captures: SnapshotCapture) -> None:
    repository = SqliteSnapshotRepository(home / "qci.db")
    try:
        for capture in captures:
            repository.save(snap, extract_measurements(snap.provider_raw["properties"]), capture)
    finally:
        repository.close()


def save_runs(home: Path, *runs: Run) -> None:
    repository = SqliteRunRepository(home / "qci.db")
    try:
        for r in runs:
            repository.save(r)
    finally:
        repository.close()


def populate(home: Path) -> None:
    """The default store: the footprint run, a run on another device, a run without a
    footprint, and one live capture of one snapshot of ``ibm_example``."""
    save_runs(
        home,
        run(),
        run(OTHER_DEVICE_RUN_ID, backend="ibm_other"),
        run(NO_FOOTPRINT_RUN_ID, qasm=None),
    )
    save_snapshot(home, snapshot(), live(SNAPSHOT_ID, LIVE_AT))


CHECK_FILE = f"""# Made-up checks for the made-up device ibm_example. Not a suggestion.
schema = "qivot.checks.1"

[[check]]
name = "cz-error"
kind = "calibration_value"
device = "{DEVICE}"
footprint_run = "{RUN_ID}"
operation = "cz"
parameter = "gate_error"
unit = ""
when = "any_above"
limit = 0.005
snapshot_max_age_hours = 26

[[check]]
name = "t1-low"
kind = "calibration_value"
device = "{DEVICE}"
footprint_run = "{RUN_ID}"
parameter = "T1"
unit = "us"
when = "any_below"
limit = 50
snapshot_max_age_hours = 26

[[check]]
name = "t1-age"
kind = "calibration_age"
device = "{DEVICE}"
footprint_run = "{RUN_ID}"
parameter = "T1"
older_than_hours = 48
snapshot_max_age_hours = "no_limit"
"""
"""cz-error is met (cz(1,2) at 0.006); t1-low and t1-age are not met."""


def value_check(name: str = "v", **keys: Any) -> str:
    """One calibration_value check, with ``keys`` replacing or (with None) removing keys."""
    base: dict[str, Any] = {
        "name": name,
        "kind": "calibration_value",
        "device": DEVICE,
        "footprint_run": RUN_ID,
        "operation": "cz",
        "parameter": "gate_error",
        "unit": "",
        "when": "any_above",
        "limit": 0.005,
        "snapshot_max_age_hours": 26,
    }
    return _table(base, keys)


def age_check(name: str = "a", **keys: Any) -> str:
    base: dict[str, Any] = {
        "name": name,
        "kind": "calibration_age",
        "device": DEVICE,
        "footprint_run": RUN_ID,
        "parameter": "T1",
        "older_than_hours": 48,
        "snapshot_max_age_hours": 26,
    }
    return _table(base, keys)


class Raw(str):
    """TOML text written as is, such as ``nan``, ``inf`` or an inline table."""


def _toml(value: Any) -> str:
    if isinstance(value, Raw):
        return str(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return f'"{value}"'
    return repr(value)


def _table(base: dict[str, Any], keys: dict[str, Any]) -> str:
    merged = {**base, **keys}
    lines = ["[[check]]"]
    for key, value in merged.items():
        if value is None:
            continue
        lines.append(f"{key} = {_toml(value)}")
    return "\n".join(lines) + "\n"


def check_file(*tables: str) -> str:
    return 'schema = "qivot.checks.1"\n\n' + "\n".join(tables)


def widen(n: int) -> Edit:
    """An edit giving the made-up device ``n`` qubits: qubit ``q`` from 3 on has T1 of
    ``100 + q`` us dated ``q`` hours before 2027-01-11T22:00Z, and cz on (q-1, q) has
    gate_error ``0.001 + q / 10000``."""

    def edit(p: dict[str, Any]) -> None:
        day = datetime(2027, 1, 11, 22, 0, tzinfo=UTC)
        for q in range(3, n):
            p["qubits"].append(
                [
                    _param("T1", 100.0 + q, "us", day - timedelta(hours=q)),
                    _param("readout_error", 0.01, "", CALIBRATED_AT),
                ]
            )
            p["gates"].append(
                {
                    "gate": "cz",
                    "name": f"cz{q - 1}_{q}",
                    "qubits": [q - 1, q],
                    "parameters": [
                        _param("gate_error", 0.001 + q / 10000, "", CALIBRATED_AT),
                    ],
                }
            )

    return edit


def chain_qasm(n: int) -> str:
    """A transpiled circuit with cz on (q-1, q) for q from 1 to n-1, measuring every qubit."""
    lines = ["OPENQASM 3.0;", 'include "stdgates.inc";', f"bit[{n}] c;"]
    lines += [f"cz ${q - 1}, ${q};" for q in range(1, n)]
    lines += [f"c[{q}] = measure ${q};" for q in range(n)]
    return "\n".join(lines) + "\n"
