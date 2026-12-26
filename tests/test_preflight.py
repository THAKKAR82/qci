"""Pre-flight: ``qivot snapshot ages --workload`` (M1.6d, ADR 0011 section 7 and amendment f).

The workload is compiled offline against a target built from the committed ``ibm_fez`` capture,
or from a modified copy of it built here; the fixture itself is never changed. No live client
is constructed and no network is used (session guard in ``conftest.py``).
"""

import json
import math
import shutil
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from qiskit import QuantumCircuit, qasm3, transpile
from qiskit.transpiler import Target
from qiskit_ibm_runtime.fake_provider import FakeFez
from qiskit_ibm_runtime.models import BackendConfiguration, BackendProperties
from qiskit_ibm_runtime.utils.backend_converter import convert_to_target
from typer.testing import CliRunner, Result

import test_run_snapshot_compare as rsc
from qivot.adapters.qiskit_ibm.adapter import QiskitFakeBackendCatalog, QiskitTranspiler
from qivot.adapters.qiskit_ibm.jsonable import from_jsonable, to_jsonable
from qivot.adapters.qiskit_ibm.preflight import (
    TARGET_OPTIONS,
    TRANSLATION_PLUGIN,
    IbmPreflightCompiler,
    build_target,
    compile_for_target,
    omit_redacted,
)
from qivot.cli.app import app
from qivot.compare.ages import NO_CONFIGURATION_REASON
from qivot.core.hashing import sha256_hex
from qivot.core.ports import LoadedWorkload
from qivot.domain.ages import (
    PREFLIGHT_METHOD_VERSION,
    AgeReportStatus,
    FootprintAgeReport,
    FootprintCompilationSource,
)
from qivot.domain.circuit import CompileConfig
from qivot.domain.comparison import FootprintStatus
from qivot.domain.snapshot import SnapshotCapture
from qivot.services import footprint_age_service
from test_cli_ages import AS_OF, LIVE_ID, LOOKUP_ID, lookup_snapshot, save
from test_footprint_ages import WORDS

ROOT = Path(__file__).resolve().parents[1]
GHZ_STAR = ROOT / "examples" / "ghz_star.py"
BELL = ROOT / "examples" / "bell.py"
GHZ_QUBITS = [136, 141, 142, 143, 144]
"""Chosen for the GHZ-star workload with seed 7 at optimization level 2 against the fixture's
target (installed qiskit 2.6.3)."""

DYNAMIC = """
from qiskit import QuantumCircuit


def build():
    qc = QuantumCircuit(2, 2)
    qc.h(0)
    qc.measure(0, 0)
    with qc.if_test((qc.clbits[0], 1)):
        qc.x(1)
    qc.measure(1, 1)
    return qc
"""
TOO_LARGE = """
from qiskit import QuantumCircuit


def build():
    qc = QuantumCircuit(200)
    qc.h(0)
    return qc
"""


def fixture_raw() -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(json.dumps(rsc.live().provider_raw))
    return raw


def load(path: Path) -> LoadedWorkload:
    return IbmPreflightCompiler().loader.load(path, "build")


def qasm(circuit: QuantumCircuit) -> str:
    return str(qasm3.dumps(circuit))


def describe(target: Target) -> dict[str, list[tuple[int, ...]] | None]:
    """Every instruction of a target with the qubits it is defined on (None: global)."""
    out: dict[str, list[tuple[int, ...]] | None] = {}
    for name in target.operation_names:
        qargs = target.qargs_for_operation_name(name)
        out[name] = None if qargs is None else sorted(qargs)
    return out


# --- from_jsonable --------------------------------------------------------------------------


def test_from_jsonable_round_trips_the_fixture_payloads() -> None:
    raw = fixture_raw()
    properties = raw["properties"]
    assert to_jsonable(from_jsonable(properties)) == properties
    configuration = omit_redacted(raw["configuration"])
    assert to_jsonable(from_jsonable(configuration)) == configuration
    decoded = from_jsonable(properties)
    assert isinstance(decoded["last_update_date"], datetime)
    assert decoded["last_update_date"].utcoffset() is not None


def test_from_jsonable_inverts_to_jsonable_on_native_payloads() -> None:
    fake = FakeFez()
    properties = fake.properties().to_dict()
    assert from_jsonable(to_jsonable(properties)) == properties
    configuration = fake.configuration().to_dict()
    assert from_jsonable(to_jsonable(configuration)) == configuration


def test_from_jsonable_decodes_every_tag() -> None:
    value = {
        "when": datetime(2026, 10, 10, 1, 2, 3, tzinfo=UTC),
        "z": complex(1.5, -2.0),
        "values": [math.inf, -math.inf, 1.0, (1, 2)],
    }
    decoded = from_jsonable(to_jsonable(value))
    assert decoded["when"] == value["when"]
    assert decoded["z"] == value["z"]
    assert decoded["values"][:3] == [math.inf, -math.inf, 1.0]
    assert decoded["values"][3] == [1, 2]
    assert math.isnan(from_jsonable({"$float": "nan"}))


@pytest.mark.parametrize(
    "payload",
    [
        {"$redacted": "key"},
        {"$unknown": 1},
        {"$datetime": "not a time"},
        {"$datetime": 5},
        {"$complex": [1.0]},
        {"$complex": ["a", 1.0]},
        {"$float": "infinity"},
        {"a": [{"b": {"$bytes": "00"}}]},
    ],
)
def test_from_jsonable_raises_on_unknown_or_malformed_tags(payload: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="tag"):
        from_jsonable(payload)


def test_the_fixture_configuration_holds_a_redacted_entry_that_is_omitted() -> None:
    """The capture redacted ``url`` (ADR 0005): ``from_jsonable`` refuses the tag, and the
    pre-flight omits the entry, whose original value is not stored."""
    configuration = fixture_raw()["configuration"]
    assert configuration["url"] == {"$redacted": "key"}
    with pytest.raises(ValueError, match=r"unknown tag '\$redacted'"):
        from_jsonable(configuration)
    assert "url" not in omit_redacted(configuration)


# --- the target and its options (amendment f, item 2) ---------------------------------------


def test_target_options_are_fixed() -> None:
    assert dict(TARGET_OPTIONS) == {
        "include_control_flow": True,
        "include_fractional_gates": False,
        "filter_faulty": True,
    }
    target = IbmPreflightCompiler().target
    assert target.options == dict(TARGET_OPTIONS)
    assert target.builder == "qiskit_ibm_runtime.utils.backend_converter.convert_to_target"
    assert target.stages_not_applied == [
        f"the translation stage plugin {TRANSLATION_PLUGIN}, which the provider's runtime "
        "backends name; the plain target was used, as qivot run uses for a fake backend"
    ]


def _native(raw: dict[str, Any]) -> tuple[BackendConfiguration, BackendProperties]:
    return (
        BackendConfiguration.from_dict(from_jsonable(omit_redacted(raw["configuration"]))),
        BackendProperties.from_dict(from_jsonable(raw["properties"])),
    )


def test_on_the_fixture_neither_option_changes_the_target() -> None:
    raw = fixture_raw()
    configuration, properties = _native(raw)
    ours = describe(build_target(raw))
    fractional = describe(
        convert_to_target(configuration, properties, include_fractional_gates=True)
    )
    unfiltered = describe(
        convert_to_target(
            configuration, properties, include_fractional_gates=False, filter_faulty=False
        )
    )
    assert ours == fractional == unfiltered
    assert "if_else" in ours


def test_include_fractional_gates_false_drops_an_added_fractional_gate() -> None:
    """A modified copy of the fixture with ``rzz`` added to the configuration."""
    raw = fixture_raw()
    raw["configuration"]["basis_gates"].append("rzz")
    raw["configuration"]["supported_instructions"].append("rzz")
    configuration, properties = _native(raw)
    assert "rzz" in convert_to_target(configuration, properties, include_fractional_gates=True)
    assert "rzz" not in build_target(raw)


def test_filter_faulty_true_drops_a_cz_marked_not_operational() -> None:
    """A modified copy of the fixture with one ``cz`` marked ``operational=0``."""
    raw = fixture_raw()
    (entry,) = [
        g for g in raw["properties"]["gates"] if g["gate"] == "cz" and g["qubits"] == [142, 141]
    ]
    entry["parameters"].append(
        {"date": entry["parameters"][0]["date"], "name": "operational", "unit": "", "value": 0}
    )
    configuration, properties = _native(raw)
    unfiltered = convert_to_target(
        configuration, properties, include_fractional_gates=False, filter_faulty=False
    )
    assert (142, 141) in unfiltered["cz"]
    assert (142, 141) not in build_target(raw)["cz"]
    assert (142, 143) in build_target(raw)["cz"]


def test_build_target_refuses_a_snapshot_without_configuration() -> None:
    from qivot.core.errors import PreflightCompilationError

    with pytest.raises(PreflightCompilationError, match="no configuration"):
        build_target({"properties": fixture_raw()["properties"]})


# --- the compilation (amendment f, items 1 and 3) -------------------------------------------


@pytest.mark.parametrize("workload", [GHZ_STAR, BELL], ids=lambda p: p.stem)
@pytest.mark.parametrize("seed", [7, 9])
def test_the_translation_plugin_changes_nothing_for_a_static_circuit(
    workload: Path, seed: int
) -> None:
    """The pre-flight does not apply the provider's translation stage plugin. If a future
    version makes it change a static circuit, this test fails and the choice is revisited."""
    target = build_target(fixture_raw())
    circuit = load(workload).native
    assert isinstance(circuit, QuantumCircuit)
    plain = transpile(circuit, target=target, optimization_level=2, seed_transpiler=seed)
    plugin = transpile(
        circuit,
        target=target,
        optimization_level=2,
        seed_transpiler=seed,
        translation_method=TRANSLATION_PLUGIN,
    )
    assert qasm(plain) == qasm(plugin)


@pytest.mark.parametrize("seed", [1, 7, 9, 42])
def test_a_fake_rebuilt_from_its_payloads_compiles_as_the_fake(seed: int) -> None:
    """``qivot run``'s compilation for ``fake_fez`` and the pre-flight compilation against a
    target rebuilt from the fake's own configuration and properties, through ``to_jsonable``
    and ``from_jsonable``, give the same transpiled OpenQASM 3."""
    resolved = QiskitFakeBackendCatalog().resolve("fake_fez")
    stored = QiskitFakeBackendCatalog().snapshot(resolved).provider_raw
    workload = load(GHZ_STAR)
    config = CompileConfig(optimization_level=2, seed_transpiler=seed)
    run = QiskitTranspiler().compile(workload, resolved, config).record
    preflight = compile_for_target(workload, build_target(stored), config)
    assert run.output.qasm3 is not None
    assert preflight.transpiled.qasm3 == run.output.qasm3
    assert preflight.layout == run.layout


# --- the service and the command ------------------------------------------------------------


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = tmp_path / "store"
    path.mkdir()
    monkeypatch.setenv("QIVOT_HOME", str(path))
    monkeypatch.delenv("QCI_HOME", raising=False)
    snap = rsc.live(snapshot_id=LIVE_ID)
    save(
        path,
        snap,
        SnapshotCapture(capture_id="CAP-LIVE", snapshot_id=LIVE_ID, captured_at=snap.captured_at),
    )
    save(
        path,
        lookup_snapshot(),
        SnapshotCapture(
            capture_id="CAP-LOOKUP",
            snapshot_id=LOOKUP_ID,
            captured_at=datetime(2026, 12, 20, 9, 30, tzinfo=UTC),
            method="historical_lookup",
            requested_before=datetime(2026, 10, 10, 1, 0, tzinfo=UTC),
        ),
    )
    yield path


def invoke(*args: str) -> Result:
    return CliRunner().invoke(app, ["snapshot", "ages", *args])


def report_of(*args: str) -> FootprintAgeReport:
    result = invoke(*args, "--json")
    assert result.exit_code == 0, result.output
    return FootprintAgeReport.model_validate_json(result.stdout)


def compilation(report: FootprintAgeReport) -> FootprintCompilationSource:
    source = report.footprint_source
    assert isinstance(source, FootprintCompilationSource)
    return source


GHZ = [LIVE_ID, "--workload", str(GHZ_STAR)]


def test_seeded_preflight_reports_the_footprint_and_is_byte_identical(home: Path) -> None:
    db = home / "qci.db"
    before = db.read_bytes()
    first = invoke(*GHZ, "--seed", "7", "--as-of", AS_OF, "--json")
    second = invoke(*GHZ, "--seed", "7", "--as-of", AS_OF, "--json")
    assert first.exit_code == 0, first.output
    assert first.stdout == second.stdout
    assert db.read_bytes() == before
    report = FootprintAgeReport.model_validate_json(first.stdout)
    assert report.status is AgeReportStatus.COMPLETE
    assert report.footprint.qubits == GHZ_QUBITS
    assert report.presence_checked is False
    source = compilation(report)
    assert source.kind == "compilation"
    assert source.method_version == PREFLIGHT_METHOD_VERSION == "qivot.footprint_ages.preflight.1"
    assert source.backend_name == "ibm_fez"
    assert source.compile_config.seed_transpiler == 7
    assert source.compile_config.optimization_level == 2
    assert source.seed_transpiler_source == "given"
    assert source.workload.entrypoint == "build"
    assert source.workload.source_sha256 == sha256_hex(GHZ_STAR.read_bytes())
    assert set(source.packages) == {"qiskit", "qiskit-ibm-runtime"}
    assert all(source.packages.values())
    assert source.target.options == dict(TARGET_OPTIONS)
    assert source.transpiled is not None
    assert source.transpiled.qasm3_sha256 is not None
    assert source.transpiled.two_qubit_gate_count == 7
    (note,) = report.notes
    assert note.startswith(
        "These qubits were chosen by one offline compilation against this snapshot's "
        "configuration and error rates, with transpiler seed 7 and optimization level 2, using "
        "qiskit.transpile "
    )
    assert "Nothing was executed." in note
    assert f"Not applied: the translation stage plugin {TRANSLATION_PLUGIN}" in note
    assert not any("Qivot chose" in n for n in report.notes)


def test_preflight_json_names_the_stage_not_applied(home: Path) -> None:
    data = json.loads(invoke(*GHZ, "--seed", "7", "--as-of", AS_OF, "--json").stdout)
    stages = data["footprint_source"]["target"]["stages_not_applied"]
    assert len(stages) == 1
    assert TRANSLATION_PLUGIN in stages[0]


def test_seed_transpiler_overrides_seed_and_defaults_match_qivot_run(home: Path) -> None:
    report = report_of(*GHZ, "--seed", "3", "--seed-transpiler", "9", "--as-of", AS_OF)
    config = compilation(report).compile_config
    assert (config.seed_transpiler, config.optimization_level) == (9, 2)
    assert compilation(report).seed_transpiler_source == "given"
    other = report_of(*GHZ, "--seed", "9", "--optimization-level", "1", "--as-of", AS_OF)
    assert compilation(other).compile_config.optimization_level == 1


def test_another_seed_can_choose_other_qubits(home: Path) -> None:
    seven = report_of(*GHZ, "--seed", "7", "--as-of", AS_OF)
    nine = report_of(*GHZ, "--seed", "9", "--as-of", AS_OF)
    assert seven.footprint.qubits != nine.footprint.qubits
    assert seven.age_report_id != nine.age_report_id


def test_without_a_seed_qivot_chooses_prints_and_records_one(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(footprint_age_service, "choose_seed", lambda: 1234)
    result = invoke(*GHZ, "--as-of", AS_OF, "--json")
    assert result.exit_code == 0, result.output
    assert "transpiler seed: 1234 (chosen; use --seed-transpiler 1234 to repeat)" in (result.stderr)
    report = FootprintAgeReport.model_validate_json(result.stdout)
    source = compilation(report)
    assert source.compile_config.seed_transpiler == 1234
    assert source.seed_transpiler_source == "chosen"
    assert report.notes[1] == (
        "No transpiler seed was given, so Qivot chose 1234. Use --seed-transpiler 1234 to "
        "repeat this compilation."
    )
    given = report_of(*GHZ, "--seed-transpiler", "1234", "--as-of", AS_OF)
    assert given.footprint == report.footprint


def test_default_text_puts_the_compilation_after_the_oldest_line(home: Path) -> None:
    result = invoke(*GHZ, "--seed", "7", "--as-of", AS_OF)
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert lines[0] == (
        "Calibration ages for the footprint of workload ghz_star.py:build (pre-flight for ibm_fez)"
    )
    assert lines[1].startswith("Oldest: qubit T1, 2.0 days old as of 2026-10-11 01:12:12Z")
    assert lines[2:4] == [
        "Pre-flight, compiled offline and not executed: 5 qubits (136, 141, 142, 143, 144); 7 "
        "two-qubit",
        "  gates; transpiler seed 7 (given); optimization level 2. Another seed can choose other "
        "qubits.",
    ]
    assert all(len(line) <= 100 for line in lines if not line.startswith("  qubit"))
    assert "Not applied: the" in result.stdout


def test_verbose_names_the_compilation(home: Path) -> None:
    result = invoke(*GHZ, "--seed", "7", "--as-of", AS_OF, "--verbose")
    assert result.exit_code == 0, result.output
    text = result.stdout
    assert (
        "footprint source: pre-flight compilation (qivot.footprint_ages.preflight.1) for "
        "ibm_fez, nothing executed"
    ) in text
    assert f"  workload {GHZ_STAR}, entrypoint build, name ghz_star_5, sha256 " in text
    assert "  transpiler seed 7 (given), optimization level 2; packages: qiskit " in text
    assert (
        "  target: qiskit_ibm_runtime.utils.backend_converter.convert_to_target "
        "(filter_faulty=True, include_control_flow=True, include_fractional_gates=False)"
    ) in text
    assert f"  not applied: the translation stage plugin {TRANSLATION_PLUGIN}" in text
    assert "  OpenQASM 3 sha256 " in text


def test_as_of_and_history_days_work_as_with_a_run(home: Path) -> None:
    """The lookup snapshot is calibrated 2026-10-09 23:19:17Z and the live one an hour later:
    a one-day window before 2026-10-11 00:00:00Z reads the live one only."""
    as_of = "2026-10-11T00:00:00Z"
    windowed = report_of(*GHZ, "--seed", "7", "--as-of", as_of, "--history-days", "1")
    assert windowed.as_of == datetime(2026, 10, 11, tzinfo=UTC)
    assert windowed.as_of_source == "given"
    assert windowed.history_window is not None
    assert windowed.history_window.days == 1
    assert windowed.history_coverage is not None
    assert windowed.history_coverage.snapshots_read == 1
    everything = report_of(*GHZ, "--seed", "7", "--as-of", as_of)
    assert everything.history_window is not None
    assert everything.history_window.days is None
    assert everything.history_coverage is not None
    assert everything.history_coverage.snapshots_read == 2
    assert invoke(*GHZ, "--seed", "7", "--history-days", "0").exit_code == 2
    assert invoke(*GHZ, "--seed", "7", "--as-of", "2026-10-11T01:12:12").exit_code == 2


def test_without_as_of_the_injected_clock_is_used(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        footprint_age_service, "utc_now", lambda: datetime(2026, 10, 12, 3, 4, 5, 678, tzinfo=UTC)
    )
    report = report_of(*GHZ, "--seed", "7")
    assert report.as_of == datetime(2026, 10, 12, 3, 4, 5, tzinfo=UTC)
    assert report.as_of_source == "now"


def test_report_id_ignores_where_the_workload_file_is(home: Path, tmp_path: Path) -> None:
    copy = tmp_path / "elsewhere" / GHZ_STAR.name
    copy.parent.mkdir()
    shutil.copy(GHZ_STAR, copy)
    here = report_of(*GHZ, "--seed", "7", "--as-of", AS_OF)
    there = report_of(LIVE_ID, "--workload", str(copy), "--seed", "7", "--as-of", AS_OF)
    assert here.age_report_id == there.age_report_id
    assert compilation(here).workload.source_path != compilation(there).workload.source_path


def test_a_dynamic_circuit_gives_the_unsupported_status(home: Path, tmp_path: Path) -> None:
    workload = tmp_path / "dynamic.py"
    workload.write_text(DYNAMIC)
    result = invoke(LIVE_ID, "--workload", str(workload), "--seed", "7", "--as-of", AS_OF)
    assert result.exit_code == 0, result.output
    assert "no footprint (unsupported_dynamic)" in result.stdout
    assert "uneven spacing" not in result.stdout
    report = report_of(LIVE_ID, "--workload", str(workload), "--seed", "7", "--as-of", AS_OF)
    assert report.status is AgeReportStatus.UNAVAILABLE
    assert report.footprint.status is FootprintStatus.UNSUPPORTED_DYNAMIC
    assert report.reason == (
        "footprint of the pre-flight compilation unsupported_dynamic: control flow "
        "(BranchingStatement) is not supported by this comparison policy"
    )
    assert report.groups == []
    assert report.history_coverage is None


def test_a_snapshot_without_configuration_is_unavailable(home: Path) -> None:
    result = invoke(LOOKUP_ID, "--workload", str(GHZ_STAR), "--seed", "7", "--as-of", AS_OF)
    assert result.exit_code == 0, result.output
    report = report_of(LOOKUP_ID, "--workload", str(GHZ_STAR), "--seed", "7", "--as-of", AS_OF)
    assert report.status is AgeReportStatus.UNAVAILABLE
    assert (
        report.reason
        == NO_CONFIGURATION_REASON
        == (
            "this snapshot has no configuration (historical lookup, D28); a target cannot be built "
            "from it"
        )
    )
    assert compilation(report).transpiled is None
    assert report.footprint.status is FootprintStatus.UNAVAILABLE
    assert not any(n.startswith("These qubits") for n in report.notes)
    assert "Pre-flight: not compiled (transpiler seed 7 (given), optimization level 2)" in (
        result.stdout
    )


def test_a_compilation_that_raises_exits_1(home: Path, tmp_path: Path) -> None:
    workload = tmp_path / "too_large.py"
    workload.write_text(TOO_LARGE)
    before = (home / "qci.db").read_bytes()
    result = invoke(LIVE_ID, "--workload", str(workload), "--seed", "7")
    assert result.exit_code == 1
    assert "error: the pre-flight compilation raised TranspilerError" in result.stderr
    assert (home / "qci.db").read_bytes() == before


@pytest.mark.parametrize("name", ["missing.py", "no_build.py"])
def test_a_workload_that_does_not_load_exits_2(home: Path, tmp_path: Path, name: str) -> None:
    (tmp_path / "no_build.py").write_text("X = 1\n")
    before = (home / "qci.db").read_bytes()
    result = invoke(LIVE_ID, "--workload", str(tmp_path / name), "--seed", "7")
    assert result.exit_code == 2
    assert result.stderr.startswith("error: ")
    assert (home / "qci.db").read_bytes() == before


@pytest.mark.parametrize(
    "args",
    [
        [LIVE_ID],
        [LIVE_ID, "--workload", str(GHZ_STAR), "--footprint-run", "latest"],
        [LIVE_ID, "--footprint-run", "latest", "--seed", "7"],
        [LIVE_ID, "--footprint-run", "latest", "--seed-transpiler", "7"],
        [LIVE_ID, "--footprint-run", "latest", "--optimization-level", "1"],
        [LIVE_ID, "--footprint-run", "latest", "--entrypoint", "build"],
        [LIVE_ID, "--workload", str(GHZ_STAR), "--optimization-level", "4"],
    ],
)
def test_usage_errors_exit_2(home: Path, args: list[str]) -> None:
    before = (home / "qci.db").read_bytes()
    assert invoke(*args).exit_code == 2
    assert (home / "qci.db").read_bytes() == before


def test_an_unknown_snapshot_exits_1(home: Path) -> None:
    assert invoke("01NOSUCHSNAPSHOT000000000", "--workload", str(GHZ_STAR)).exit_code == 1


def test_preflight_output_avoids_the_judging_words(
    home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(footprint_age_service, "choose_seed", lambda: 5)
    workload = tmp_path / "dynamic.py"
    workload.write_text(DYNAMIC)
    outputs = [
        invoke(*GHZ, "--as-of", AS_OF, *extra).stdout for extra in ([], ["--verbose"], ["--json"])
    ]
    outputs.append(invoke(LOOKUP_ID, "--workload", str(GHZ_STAR), "--verbose").stdout)
    outputs.append(invoke(LIVE_ID, "--workload", str(workload), "--verbose").stdout)
    for text in outputs:
        assert text
        assert WORDS.search(text) is None, WORDS.search(text)
