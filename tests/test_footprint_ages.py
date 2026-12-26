"""Calibration ages of a footprint in a stored snapshot (M1.6b, ADR 0011), fully offline.

The footprint comes from the seeded GHZ-star run on ``fake_fez`` of
``tests/test_run_snapshot_compare.py``; the snapshot is the committed ``ibm_fez`` capture, or
a deterministic edit of it. No live client is constructed and no network is used.
"""

import inspect
import json
import re
import statistics
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import test_run_snapshot_compare as rsc
from qivot.adapters.qiskit_ibm import calibration as ibm_calibration
from qivot.adapters.qiskit_ibm.calibration import (
    NON_MEASUREMENT_PARAMETERS,
    NON_MEASUREMENT_PARAMETERS_NAME,
    IbmNonMeasurementIndex,
    footprint_age_support,
)
from qivot.cli import render_ages as render_module
from qivot.cli.render_ages import (
    AGE_NOTE,
    excluded_line,
    held_by,
    render_ages,
    render_ages_summary,
    wrap,
)
from qivot.compare import ages as ages_module
from qivot.compare.ages import (
    LIMITATIONS,
    LOOKUP_NOTE,
    LOOKUP_ONLY_REASON,
    NO_ENTRIES,
    PRESENCE_NOT_CHECKED,
    footprint_ages,
)
from qivot.domain.ages import (
    FOOTPRINT_AGES_METHOD_VERSION,
    AgeGroup,
    AgeReportStatus,
    FootprintAgeReport,
    FootprintRunSource,
)
from qivot.domain.comparison import ComparisonPolicy, ResourceKind
from qivot.domain.metric import EvidenceKind, Metric
from qivot.domain.run import Run
from qivot.domain.snapshot import (
    RUN_SNAPSHOT_COMPARISON_METHOD_VERSION,
    SNAPSHOT_COMPARISON_METHOD_VERSION,
    CalibrationSnapshot,
    SnapshotCapture,
)

SRC = Path(__file__).resolve().parents[1] / "src" / "qivot"
SUPPORT = {"qiskit_ibm": footprint_age_support()}
LIVE_AT = datetime(2026, 10, 10, 1, 12, 12, 959668, tzinfo=UTC)
"""The fixture's one live capture."""
AS_OF = datetime(2026, 10, 11, 1, 12, 12, tzinfo=UTC)
QUBITS = [136, 141, 142, 143, 144]
CZ = [(142, 141), (142, 143), (143, 136), (143, 142), (143, 144)]
WORDS = re.compile(
    r"better|worse|regress|improv|degrad|\bpass|fail|significan|verdict|caus|stale|outdated|"
    r"accurate|realistic|adequate|fresh|expired|out of date|up to date|trust",
    re.IGNORECASE,
)
"""ADR 0011 section 9: rule 8 words plus the age-specific ones."""


# --- inputs ----------------------------------------------------------------------------------


def live_capture(snapshot_id: str, at: datetime, capture_id: str = "C-LIVE") -> SnapshotCapture:
    return SnapshotCapture(capture_id=capture_id, snapshot_id=snapshot_id, captured_at=at)


def lookup_capture(snapshot_id: str, at: datetime, capture_id: str = "C-LOOKUP") -> SnapshotCapture:
    return SnapshotCapture(
        capture_id=capture_id,
        snapshot_id=snapshot_id,
        captured_at=at,
        method="historical_lookup",
        requested_before=at.replace(microsecond=0),
    )


def ages(
    run: Run | None = None,
    snapshot: CalibrationSnapshot | None = None,
    captures: Sequence[SnapshotCapture] | None = None,
    as_of: datetime = AS_OF,
) -> FootprintAgeReport:
    snap = snapshot or rsc.live()
    caps = (
        list(captures)
        if captures is not None
        else [live_capture(snap.snapshot_id, snap.captured_at)]
    )
    return footprint_ages(run or rsc.fake_fez_run(), snap, caps, as_of, "given", SUPPORT.get)


def run_source(r: FootprintAgeReport) -> FootprintRunSource:
    """The report's footprint source, which is a run's in this module."""
    assert isinstance(r.footprint_source, FootprintRunSource)
    return r.footprint_source


def group(r: FootprintAgeReport, operation: str | None, parameter: str) -> AgeGroup:
    (g,) = [x for x in r.groups if x.operation == operation and x.parameter == parameter]
    return g


def set_date(entry: dict[str, Any], when: datetime | None) -> None:
    if when is None:
        entry.pop("date", None)
    else:
        entry["date"] = {"$datetime": when.isoformat()}


def qubit_edit(qubit: int, name: str, **fields: Any) -> rsc.Edit:
    def edit(p: dict[str, Any]) -> None:
        entry = rsc._qubit(p, qubit, name)
        if "date" in fields:
            set_date(entry, fields.pop("date"))
        entry.update(fields)

    return edit


def with_qasm(qasm3: str) -> Run:
    data = rsc.fake_fez_run().model_dump(mode="json")
    data["compilation"]["output"]["qasm3"] = qasm3
    return Run.model_validate(data)


def assert_no_ages(r: FootprintAgeReport) -> None:
    assert r.groups == [] and r.oldest_overall == []
    assert r.excluded == [] and r.unavailable_resources == []


def every_age(r: FootprintAgeReport) -> list[Metric]:
    """Every age, oldest and median. ``capture_to_as_of`` is a time difference, not an age,
    and is negative when as_of precedes the capture."""
    found: list[Metric] = []
    for g in r.groups:
        for e in g.entries:
            found += [m for m in (e.age_at_capture, e.age_at_as_of) if m]
        found += [m for m in (g.median_at_capture, g.median_at_as_of) if m]
        found += [o.age for o in (g.oldest_at_capture, g.oldest_at_as_of) if o]
    return found


# --- the exclusion list (ADR 0011 section 4) ---------------------------------------------------


def test_exclusion_list_has_exactly_three_keys() -> None:
    assert len(NON_MEASUREMENT_PARAMETERS) == 3
    assert set(NON_MEASUREMENT_PARAMETERS) == {
        ("rz", None),
        (None, "gate_length"),
        (None, "readout_length"),
    }
    assert NON_MEASUREMENT_PARAMETERS_NAME == "qiskit_ibm NON_MEASUREMENT_PARAMETERS"


def test_each_key_and_its_reason() -> None:
    index = IbmNonMeasurementIndex()
    rz = NON_MEASUREMENT_PARAMETERS[("rz", None)]
    duration = NON_MEASUREMENT_PARAMETERS[(None, "gate_length")]
    assert rz.startswith("virtual gate: rz is applied in software")
    assert duration == "configured duration, not a measured value (D24)"
    assert NON_MEASUREMENT_PARAMETERS[(None, "readout_length")] == duration
    assert index.reason("rz", "gate_error") == rz
    assert index.reason("rz", "anything") == rz
    assert index.reason("rz", "gate_length") == rz, "the operation-specific key wins"
    assert index.reason("sx", "gate_length") == duration
    assert index.reason("cz", "gate_length") == duration
    assert index.reason(None, "readout_length") == duration
    assert index.reason(None, "gate_length") == duration
    assert index.source == NON_MEASUREMENT_PARAMETERS_NAME


def test_names_are_never_matched_by_substring() -> None:
    index = IbmNonMeasurementIndex()
    for operation, parameter in (
        (None, "rz_like"),
        ("rz_like", "gate_error"),
        ("sx", "gate_length_x"),
        (None, "readout_length2"),
        (None, "T1"),
        ("sx", "gate_error"),
        ("cz", "gate_error"),
        (None, "rz"),
    ):
        assert index.reason(operation, parameter) is None, (operation, parameter)


def test_an_unlisted_parameter_gets_an_age() -> None:
    def add(p: dict[str, Any]) -> None:
        p["qubits"][136].append(
            {
                "name": "rz_like",
                "unit": "",
                "value": 0.5,
                "date": {"$datetime": "2026-10-09T12:00:00+00:00"},
            }
        )

    r = ages(snapshot=rsc.live(add))
    g = group(r, None, "rz_like")
    (entry,) = g.entries
    assert entry.age_at_as_of is not None
    assert (
        entry.age_at_as_of.value == (AS_OF - datetime(2026, 10, 9, 12, tzinfo=UTC)).total_seconds()
    )
    assert g.not_reported == [(q,) for q in QUBITS if q != 136]


def test_rz_gate_length_is_reported_once_with_the_rz_reason() -> None:
    r = ages()
    rz_lengths = [e for e in r.excluded if e.operation == "rz" and e.parameter == "gate_length"]
    assert len(rz_lengths) == len(QUBITS)
    assert {e.reason for e in rz_lengths} == {NON_MEASUREMENT_PARAMETERS[("rz", None)]}
    keys = [(e.resource_kind, e.operation, e.qubits, e.parameter) for e in r.excluded]
    assert len(keys) == len(set(keys))


def test_core_and_compare_name_no_provider_parameter_or_operation() -> None:
    names = ("rz", "gate_length", "readout_length", "measure", "delay", "general", "sx", "cz")
    for path in (
        SRC / "compare" / "ages.py",
        SRC / "core" / "ports.py",
        SRC / "domain" / "ages.py",
    ):
        text = path.read_text(encoding="utf-8")
        for name in names:
            assert f'"{name}"' not in text and f"'{name}'" not in text, (path.name, name)


# --- the fixture case: both ages, their constant gap, groups --------------------------------


def test_fixture_report_is_complete_with_both_ages() -> None:
    r = ages()
    assert r.status is AgeReportStatus.COMPLETE and r.reason is None
    assert r.method_version == FOOTPRINT_AGES_METHOD_VERSION == "qivot.footprint_ages.1"
    assert r.as_of == AS_OF and r.as_of_source == "given"
    assert r.snapshot.first_live_capture_at == LIVE_AT
    assert r.snapshot.live_captures == 1 and r.snapshot.lookup_captures == 0
    assert r.capture_to_as_of is not None
    assert r.capture_to_as_of.value == (AS_OF - LIVE_AT).total_seconds()
    assert r.age_at_capture_unavailable_reason is None
    assert [(g.operation, g.parameter) for g in r.groups] == [
        ("cz", "gate_error"),
        ("sx", "gate_error"),
        (None, "T1"),
        (None, "T2"),
        (None, "init_error"),
        (None, "prob_meas0_prep1"),
        (None, "prob_meas1_prep0"),
        (None, "readout_error"),
    ]
    for g in r.groups:
        assert g.footprint_resources == len(g.entries) == 5
        assert g.with_age_at_capture == g.with_age_at_as_of == 5
        assert g.not_reported == [] and g.no_date == 0
    assert r.limitations == LIMITATIONS
    assert r.notes[0] == rsc.MAPPING_NOTE
    assert r.notes[1].startswith("This footprint was chosen when compiling for fake_fez")
    assert "(calibrated 2025-02-26)" in r.notes[1] and "for ibm_fez now" in r.notes[1]


def test_age_values_and_their_constant_gap() -> None:
    r = ages()
    gap = r.capture_to_as_of
    assert gap is not None
    for g in r.groups:
        for e in g.entries:
            assert e.measured_at is not None
            assert e.age_at_capture is not None and e.age_at_as_of is not None
            assert e.age_at_capture.value == (LIVE_AT - e.measured_at).total_seconds()
            assert e.age_at_as_of.value == (AS_OF - e.measured_at).total_seconds()
            assert e.age_at_as_of.value - e.age_at_capture.value == pytest.approx(
                gap.value, abs=1e-6
            )
            assert e.age_at_capture.method == "first live captured_at minus measured_at"
            assert e.age_at_as_of.method == "as_of minus measured_at"


def test_every_age_is_a_calculated_metric_in_seconds() -> None:
    for m in every_age(ages()):
        assert m.kind is EvidenceKind.CALCULATED
        assert m.unit == "s" and m.method_version == "1"
        assert m.value >= 0


def test_t1_value_and_unit_as_the_provider_gave_them() -> None:
    (e,) = [e for e in group(ages(), None, "T1").entries if e.qubits == (136,)]
    assert e.value == 97.85513846681525 and e.unit == "us"
    assert e.measured_at == datetime(2026, 10, 9, 0, 12, 21, tzinfo=UTC)


def test_ties_for_the_oldest_are_all_listed() -> None:
    g = group(ages(), None, "T1")
    assert g.oldest_at_as_of is not None and g.oldest_at_capture is not None
    assert g.oldest_at_as_of.resources == [(q,) for q in QUBITS]
    assert g.oldest_at_capture.resources == g.oldest_at_as_of.resources
    assert g.oldest_at_as_of.measured_at == datetime(2026, 10, 9, 0, 12, 21, tzinfo=UTC)
    sx = group(ages(), "sx", "gate_error")
    assert sx.oldest_at_as_of is not None and sx.oldest_at_as_of.resources == [(141,), (143,)]


def test_oldest_overall_names_its_group_and_every_resource() -> None:
    r = ages()
    (o,) = r.oldest_overall
    assert (o.resource_kind, o.operation, o.parameter) == (ResourceKind.QUBIT, None, "T1")
    assert o.resources == [(q,) for q in QUBITS]
    assert o.age_at_as_of.value == (AS_OF - o.measured_at).total_seconds()
    assert o.age_at_capture is not None


def test_oldest_overall_lists_every_group_sharing_the_earliest_date() -> None:
    t1 = datetime(2026, 10, 9, 0, 12, 21, tzinfo=UTC)
    r = ages(snapshot=rsc.live(qubit_edit(141, "T2", date=t1)))
    assert [(o.operation, o.parameter, o.resources) for o in r.oldest_overall] == [
        (None, "T1", [(q,) for q in QUBITS]),
        (None, "T2", [(141,)]),
    ]


def test_median_definitions() -> None:
    g = group(ages(), "cz", "gate_error")
    values = [e.age_at_as_of.value for e in g.entries if e.age_at_as_of]
    assert g.median_at_as_of is not None
    assert g.median_at_as_of.value == statistics.median(values)
    assert g.median_at_as_of.method == "statistics.median of age_at_as_of over the group's entries"


def test_median_of_an_even_count_is_the_mean_of_the_middle_two() -> None:
    r = ages(snapshot=rsc.live(qubit_edit(136, "T1", date=None)))
    g = group(r, None, "T1")
    aged = sorted(e.age_at_as_of.value for e in g.entries if e.age_at_as_of)
    assert len(aged) == 4
    assert g.median_at_as_of is not None
    assert g.median_at_as_of.value == (aged[1] + aged[2]) / 2


def test_median_and_oldest_of_one_entry_equal_that_entry() -> None:
    def add(p: dict[str, Any]) -> None:
        p["qubits"][136].append(
            {
                "name": "solo",
                "unit": "",
                "value": 1.0,
                "date": {"$datetime": "2026-10-09T06:00:00+00:00"},
            }
        )

    g = group(ages(snapshot=rsc.live(add)), None, "solo")
    (e,) = g.entries
    assert g.median_at_as_of == g.median_at_as_of and g.median_at_as_of is not None
    assert e.age_at_as_of is not None and g.oldest_at_as_of is not None
    assert g.median_at_as_of.value == e.age_at_as_of.value == g.oldest_at_as_of.age.value


def test_a_group_with_no_ages_has_null_figures() -> None:
    r = ages(snapshot=rsc.live(*(qubit_edit(q, "T1", date=None) for q in QUBITS)))
    g = group(r, None, "T1")
    assert g.no_date == 5 and g.with_age_at_as_of == 0 and g.with_age_at_capture == 0
    assert g.oldest_at_capture is None and g.oldest_at_as_of is None
    assert g.median_at_capture is None and g.median_at_as_of is None
    assert r.status is AgeReportStatus.PARTIAL
    assert all(o.parameter != "T1" for o in r.oldest_overall)


def test_no_footprint_wide_median_mean_or_score() -> None:
    fields = set(FootprintAgeReport.model_fields)
    assert not {f for f in fields if re.search(r"median|mean|average|score", f)}


# --- captures: first live capture, lookups -----------------------------------------------------


def test_age_at_capture_uses_the_earliest_live_capture() -> None:
    snap = rsc.live()
    early = LIVE_AT - timedelta(hours=3)
    caps = [
        lookup_capture(snap.snapshot_id, early - timedelta(hours=5)),
        live_capture(snap.snapshot_id, LIVE_AT + timedelta(hours=2), "C2"),
        live_capture(snap.snapshot_id, early, "C1"),
    ]
    r = ages(snapshot=snap, captures=caps)
    assert r.snapshot.first_live_capture_at == early
    assert r.snapshot.live_captures == 2 and r.snapshot.lookup_captures == 1
    (e,) = [e for e in group(r, None, "T1").entries if e.qubits == (136,)]
    assert e.age_at_capture is not None and e.measured_at is not None
    assert e.age_at_capture.value == (early - e.measured_at).total_seconds()
    assert r.capture_to_as_of is not None
    assert r.capture_to_as_of.value == (AS_OF - early).total_seconds()


def test_a_lookup_only_snapshot_has_no_age_at_capture() -> None:
    snap = rsc.live()
    r = ages(snapshot=snap, captures=[lookup_capture(snap.snapshot_id, LIVE_AT)])
    assert r.status is AgeReportStatus.COMPLETE
    assert r.snapshot.first_live_capture_at is None
    assert r.age_at_capture_unavailable_reason == LOOKUP_ONLY_REASON
    assert r.capture_to_as_of is None
    assert LOOKUP_NOTE in r.notes
    for g in r.groups:
        assert g.with_age_at_capture == 0 and g.oldest_at_capture is None
        assert g.median_at_capture is None
        for e in g.entries:
            assert e.age_at_capture is None
            assert e.age_at_capture_unavailable_reason == "no_live_capture"
            assert e.age_at_as_of is not None
    assert all(o.age_at_capture is None for o in r.oldest_overall)


# --- edge cases (ADR 0011 section 5) -------------------------------------------------------------


def test_a_value_with_no_date_has_null_ages_never_zero() -> None:
    r = ages(snapshot=rsc.live(qubit_edit(142, "T2", date=None)))
    g = group(r, None, "T2")
    (e,) = [e for e in g.entries if e.qubits == (142,)]
    assert e.measured_at is None and e.age_at_capture is None and e.age_at_as_of is None
    assert e.age_at_capture_unavailable_reason == e.age_at_as_of_unavailable_reason == "no_date"
    assert g.no_date == 1 and g.with_age_at_as_of == 4 and len(g.entries) == 5
    assert r.status is AgeReportStatus.PARTIAL


def test_a_date_after_as_of_has_no_age_as_of_and_no_negative_age() -> None:
    late = datetime(2026, 10, 9, 23, 0, tzinfo=UTC)
    r = ages(snapshot=rsc.live(qubit_edit(143, "T1", date=late)), as_of=late - timedelta(hours=1))
    (e,) = [e for e in group(r, None, "T1").entries if e.qubits == (143,)]
    assert e.age_at_as_of is None and e.age_at_as_of_unavailable_reason == "date_after_as_of"
    assert e.age_at_capture is not None and e.age_at_capture_unavailable_reason is None
    assert group(r, None, "T1").date_after_as_of == 1
    assert r.status is AgeReportStatus.PARTIAL
    assert all(m.value >= 0 for m in every_age(r))


def test_a_date_after_the_capture_has_no_age_at_capture() -> None:
    after = LIVE_AT + timedelta(minutes=5)
    r = ages(snapshot=rsc.live(qubit_edit(144, "readout_error", date=after)))
    g = group(r, None, "readout_error")
    (e,) = [e for e in g.entries if e.qubits == (144,)]
    assert e.age_at_capture is None and e.age_at_capture_unavailable_reason == "date_after_capture"
    assert e.age_at_as_of is not None and e.age_at_as_of_unavailable_reason is None
    assert g.date_after_capture == 1
    assert r.status is AgeReportStatus.COMPLETE, "every entry still has an age as of"


def test_as_of_before_the_capture_and_before_calibrated_at_gives_notes() -> None:
    before_capture = LIVE_AT - timedelta(minutes=10)
    r = ages(as_of=before_capture.replace(microsecond=0))
    assert any("is before this snapshot's first live capture" in n for n in r.notes)
    assert not any("calibrated_at" in n for n in r.notes)
    early = datetime(2026, 10, 9, 12, 0, tzinfo=UTC)
    r = ages(as_of=early)
    assert any("is before this snapshot's first live capture" in n for n in r.notes)
    assert any(
        "is before this snapshot's calibrated_at (2026-10-10 00:19:17Z)" in n for n in r.notes
    )
    assert r.capture_to_as_of is not None and r.capture_to_as_of.value < 0


def test_an_unavailable_value_with_a_date_keeps_both_ages() -> None:
    r = ages(snapshot=rsc.live(qubit_edit(141, "T1", value={"$float": "nan"})))
    (e,) = [e for e in group(r, None, "T1").entries if e.qubits == (141,)]
    assert e.value is None
    assert e.age_at_capture is not None and e.age_at_as_of is not None


def test_a_parameter_not_reported_by_one_resource() -> None:
    r = ages(snapshot=rsc.live(rsc._drop_qubit_parameter(142, "init_error")))
    g = group(r, None, "init_error")
    assert g.not_reported == [(142,)]
    assert len(g.entries) == 4 and g.footprint_resources == 5
    assert all(e.qubits != (142,) for e in g.entries)
    assert r.status is AgeReportStatus.PARTIAL


def test_a_resource_with_no_calibration_entry() -> None:
    def drop(p: dict[str, Any]) -> None:
        p["gates"] = [
            g for g in p["gates"] if not (g["gate"] == "cz" and g["qubits"] == [143, 144])
        ]

    r = ages(snapshot=rsc.live(drop))
    (u,) = r.unavailable_resources
    assert (u.resource_kind, u.operation, u.qubits) == (ResourceKind.OPERATION, "cz", (143, 144))
    assert u.note == "no calibration entry for this operation on these ordered qubits"
    assert len(group(r, "cz", "gate_error").entries) == 4
    assert r.status is AgeReportStatus.PARTIAL


def test_an_unavailable_footprint() -> None:
    data = rsc.fake_fez_run().model_dump(mode="json")
    data["compilation"]["output"]["qasm3"] = None
    r = ages(run=Run.model_validate(data))
    assert r.status is AgeReportStatus.UNAVAILABLE
    assert r.reason is not None and "unavailable: no transpiled OpenQASM 3" in r.reason
    assert_no_ages(r)


def test_a_dynamic_footprint() -> None:
    qasm = "OPENQASM 3.0;\nbit[1] c;\nc[0] = measure $136;\nif (c[0]) {\n  x $136;\n}\n"
    r = ages(run=with_qasm(qasm))
    assert r.status is AgeReportStatus.UNAVAILABLE
    assert r.reason is not None and "unsupported_dynamic" in r.reason
    assert_no_ages(r)


def test_no_in_scope_entry_is_unavailable() -> None:
    qasm = "OPENQASM 3.0;\nbit[1] c;\nrz(0.5) $136;\nc[0] = measure $136;\n"

    def bare(p: dict[str, Any]) -> None:
        p["qubits"][136] = [e for e in p["qubits"][136] if e["name"] == "readout_length"]

    r = ages(run=with_qasm(qasm), snapshot=rsc.live(bare))
    assert r.status is AgeReportStatus.UNAVAILABLE and r.reason == NO_ENTRIES
    assert r.groups == []
    assert {(e.operation, e.parameter) for e in r.excluded} >= {
        ("rz", "gate_error"),
        ("rz", "gate_length"),
        (None, "readout_length"),
        ("measure", None),
    }


def test_excluded_entries_include_general_measure_and_delay() -> None:
    qasm = (
        'OPENQASM 3.0;\ninclude "stdgates.inc";\nbit[1] c;\nsx $136;\nrz(0.5) $136;\n'
        "cz $142, $141;\ndelay[100dt] $136;\nc[0] = measure $136;\n"
    )
    r = ages(run=with_qasm(qasm))
    reader = "qiskit_ibm calibration reader"
    by_op = {(e.resource_kind, e.operation, e.qubits, e.parameter): e for e in r.excluded}
    measure = by_op[("operation", "measure", (136,), None)]
    assert "reported under the measured qubit" in measure.reason and "D22" in measure.reason
    assert measure.source == reader
    delay = by_op[("operation", "delay", (136,), None)]
    assert delay.reason == "the provider reports no calibration for delay"
    assert delay.source == reader
    general = by_op[("unscoped", None, (), None)]
    assert general.reason.startswith("general: pairwise/global parameters")
    assert general.source == reader
    assert (
        by_op[("operation", "rz", (136,), "gate_error")].source == NON_MEASUREMENT_PARAMETERS_NAME
    )
    assert (
        by_op[("operation", "sx", (136,), "gate_length")].source == NON_MEASUREMENT_PARAMETERS_NAME
    )
    assert by_op[("qubit", None, (136,), "readout_length")].parameter == "readout_length"
    grouped = {(g.operation, g.parameter) for g in r.groups}
    assert not {op for op, _ in grouped} & {"measure", "delay", "rz"}
    assert not {p for _, p in grouped} & {"gate_length", "readout_length"}
    assert r.unavailable_resources == []


def test_every_excluded_footprint_entry_is_listed() -> None:
    r = ages()
    counts: dict[tuple[str | None, str | None], int] = {}
    for e in r.excluded:
        counts[(e.operation, e.parameter)] = counts.get((e.operation, e.parameter), 0) + 1
    assert counts == {
        ("cz", "gate_length"): 5,
        ("sx", "gate_length"): 5,
        ("rz", "gate_error"): 5,
        ("rz", "gate_length"): 5,
        (None, "readout_length"): 5,
        ("measure", None): 5,
        (None, None): 1,
    }


# --- devices: same device, mapped fake, refused mismatch, presence -------------------------------


def test_same_device_name_is_accepted_without_presence_check() -> None:
    run = rsc.run_with(backend={"name": "ibm_fez"})
    r = ages(run=run)
    assert r.status is AgeReportStatus.COMPLETE
    assert run_source(r).device_mapping is None and r.presence_checked is False
    assert rsc.MAPPING_NOTE not in r.notes


def test_mapped_fake_with_every_resource_present() -> None:
    r = ages()
    mapping = run_source(r).device_mapping
    assert mapping is not None
    assert (mapping.fake, mapping.device, mapping.source) == (
        "fake_fez",
        "ibm_fez",
        "qiskit_ibm FAKE_DEVICE_SOURCES",
    )
    assert run_source(r).recorded_device == "ibm_fez"
    assert r.presence_checked is True and r.missing_resources == []


def test_mapped_fake_with_missing_resources_names_each_one() -> None:
    def shrink(c: dict[str, Any]) -> None:
        c["n_qubits"] = 142
        for gate in c["gates"]:
            if gate["name"] == "cz":
                gate["coupling_map"] = [q for q in gate["coupling_map"] if q != [142, 141]]

    r = ages(snapshot=rsc.live(config=shrink))
    assert r.status is AgeReportStatus.NOT_APPLICABLE
    assert r.presence_checked is True
    # A qubit is present below n_qubits; a gate when its coupling map holds the ordered
    # qubits; measure when its qubits are present (the existing adapter rule).
    assert r.missing_resources == [
        "qubit 142",
        "qubit 143",
        "qubit 144",
        "cz(142,141)",
        "measure(142)",
        "measure(143)",
        "measure(144)",
    ]
    assert r.reason is not None
    for label in r.missing_resources:
        assert label in r.reason
    assert_no_ages(r)


def test_one_missing_gate_is_named() -> None:
    def drop_pair(c: dict[str, Any]) -> None:
        for gate in c["gates"]:
            if gate["name"] == "cz":
                gate["coupling_map"] = [q for q in gate["coupling_map"] if q != [143, 136]]

    r = ages(snapshot=rsc.live(config=drop_pair))
    assert r.status is AgeReportStatus.NOT_APPLICABLE
    assert r.missing_resources == ["cz(143,136)"]


def test_mapped_fake_against_a_snapshot_without_configuration() -> None:
    snap = rsc.live()
    raw = {k: v for k, v in snap.provider_raw.items() if k != "configuration"}
    snap = snap.model_copy(update={"provider_raw": raw})
    r = ages(snapshot=snap, captures=[lookup_capture(snap.snapshot_id, LIVE_AT)])
    assert r.presence_checked is False
    assert PRESENCE_NOT_CHECKED in r.notes
    assert "presence could not be checked" in PRESENCE_NOT_CHECKED
    assert r.missing_resources == []
    assert r.status is AgeReportStatus.COMPLETE
    assert len(r.groups) == 8


def test_an_unmapped_fake_is_refused() -> None:
    r = ages(run=rsc.run_with(backend={"name": "fake_torino"}))
    assert r.status is AgeReportStatus.NOT_APPLICABLE
    assert r.reason is not None
    assert "fake_torino" in r.reason and "ibm_fez" in r.reason
    assert "has no entry in qiskit_ibm FAKE_DEVICE_SOURCES" in r.reason
    assert run_source(r).device_mapping is None
    assert_no_ages(r)


def test_a_fake_mapped_to_another_device_is_refused() -> None:
    r = ages(snapshot=rsc.live(backend_name="ibm_kingston"))
    assert r.status is AgeReportStatus.NOT_APPLICABLE
    assert r.reason is not None and "lists fake_fez against ibm_fez, not ibm_kingston" in r.reason
    assert_no_ages(r)


def test_a_recorded_device_that_differs_from_the_mapping_is_refused() -> None:
    def rename(p: dict[str, Any]) -> None:
        p["backend_name"] = "ibm_torino"

    r = ages(run=rsc.run_with(rename))
    assert r.status is AgeReportStatus.NOT_APPLICABLE
    assert (
        r.reason == "the run's recorded calibration names ibm_torino, not the mapped device ibm_fez"
    )
    assert_no_ages(r)


def test_another_provider_is_refused() -> None:
    r = ages(run=rsc.run_with(backend={"provider": "other"}))
    assert r.status is AgeReportStatus.NOT_APPLICABLE
    assert r.reason is not None and "provider other" in r.reason
    assert_no_ages(r)


def test_a_provider_without_support_is_unavailable() -> None:
    snap = rsc.live(provider="other")
    run = rsc.run_with(backend={"provider": "other"})
    r = ages(run=run, snapshot=snap)
    assert r.status is AgeReportStatus.UNAVAILABLE
    assert r.reason == "no footprint age support for provider 'other'"


# --- identity, wording, rendering ----------------------------------------------------------------


def test_report_id_depends_on_as_of_but_not_on_captures() -> None:
    snap = rsc.live()
    a = ages(snapshot=snap)
    b = ages(snapshot=snap, captures=[live_capture(snap.snapshot_id, LIVE_AT - timedelta(hours=1))])
    c = ages(snapshot=snap, as_of=AS_OF + timedelta(seconds=1))
    assert a.age_report_id == b.age_report_id != c.age_report_id
    assert a.age_report_id.startswith("sha256:")


def _reports() -> list[FootprintAgeReport]:
    snap = rsc.live()
    return [
        ages(),
        ages(captures=[lookup_capture(snap.snapshot_id, LIVE_AT)]),
        ages(run=rsc.run_with(backend={"name": "fake_torino"})),
        ages(
            snapshot=rsc.live(
                rsc._drop_qubit_parameter(142, "init_error"), qubit_edit(136, "T1", date=None)
            )
        ),
        ages(as_of=datetime(2026, 10, 9, 12, tzinfo=UTC)),
    ]


def test_output_contains_none_of_the_listed_words() -> None:
    for r in _reports():
        for text in (r.model_dump_json(indent=2), render_ages_summary(r), render_ages(r)):
            assert WORDS.search(text) is None, WORDS.search(text)


def test_text_summary_puts_the_oldest_value_first() -> None:
    lines = render_ages_summary(ages()).splitlines()
    assert lines[1] == (
        "Oldest: qubit T1, 2.0 days old as of 2026-10-11 01:12:12Z (25.0 h at capture), "
        "on all 5 qubits."
    )


def test_text_summary_table_units_and_short_notes() -> None:
    summary = render_ages_summary(ages())
    assert "as of 2026-10-11 01:12:12Z (given); capture to as-of 24.0 h" in summary
    table = summary.split("Oldest age per parameter group")[1].split("stored interval: ")[0]
    rows = table.splitlines()[1:]
    assert rows[0].split() == [
        "group",
        "n",
        "at",
        "capture",
        "as",
        "of",
        "stored",
        "interval,",
        "upper",
        "bound",
        "held",
        "by",
    ]
    for line in rows[1:]:
        if line.strip():
            assert len(re.findall(r" h\b| days\b", line)) == 2, line
    assert "median" not in table.lower().replace("medians and interval series: --verbose", "")
    assert (
        "qubit T1                5      25.0 h  2.0 days  not read"
        "                      all 5 qubits" in summary
    )
    assert "qubits 141, 143" in summary
    assert summary.count("note: ") == 1
    assert "note: qubits chosen when compiling for fake_fez, the fake of ibm_fez" in summary
    assert "\n".join(wrap(AGE_NOTE)) in summary and LIMITATIONS[1] not in summary
    assert summary.endswith("Full detail: rerun with --verbose. Machine-readable: --json.")
    assert len(summary.splitlines()) <= 30


def test_one_exclusion_line_matches_the_reasons() -> None:
    r = ages()
    line = excluded_line(r.excluded)
    assert line == (
        "31 entries excluded, no age: 25 are not physical measurements (gate_length, "
        "readout_length, rz); 6 have no calibration read for a footprint resource (data not "
        "scoped to resources, measure); see --verbose."
    )
    named = [e for e in r.excluded if e.parameter is not None]
    assert {e.source for e in named} == {NON_MEASUREMENT_PARAMETERS_NAME}
    assert all("measured value" in e.reason or "virtual gate" in e.reason for e in named)
    whole = [e for e in r.excluded if e.parameter is None]
    assert {e.source for e in whole} == {"qiskit_ibm calibration reader"}
    assert len(line.splitlines()) == 1 and "\n".join(wrap(line)) in render_ages_summary(r)


def test_ages_from_48_hours_are_days() -> None:
    def metric(seconds: float) -> Metric:
        return Metric(
            name="x",
            value=seconds,
            unit="s",
            kind=EvidenceKind.CALCULATED,
            method="m",
            method_version="1",
        )

    assert render_module._age(metric(47.9 * 3600)) == "47.9 h"
    assert render_module._age(metric(48 * 3600)) == "2.0 days"
    assert render_module._age(metric(73 * 3600)) == "3.0 days"
    assert render_module._age(metric(-50 * 3600)) == "-2.1 days"
    assert render_module._age(None) == "none"
    late = ages(as_of=datetime(2026, 10, 14, 1, 12, 12, tzinfo=UTC))
    assert "capture to as-of 4.0 days" in render_ages_summary(late)


def test_resource_lists_are_shortened_only_in_the_summary() -> None:
    q, op = ResourceKind.QUBIT, ResourceKind.OPERATION
    assert held_by(q, None, [(1,), (2,), (3,)], 3) == "all 3 qubits"
    assert held_by(q, None, [(141,), (143,)], 5) == "qubits 141, 143"
    assert held_by(q, None, [(7,)], 1) == "qubit 7"
    assert held_by(op, "cz", [(1, 2), (2, 3)], 2) == "all 2 cz gates"
    assert held_by(op, "cz", [(1, 2)], 2) == "cz(1,2)"
    verbose = render_ages(ages())
    assert "held by qubit 136, qubit 141, qubit 142, qubit 143, qubit 144" in verbose
    assert "median at capture: " in verbose
    assert "Oldest overall (every resource):" in verbose


def test_lookup_only_summary_says_no_age_at_capture() -> None:
    snap = rsc.live()
    summary = render_ages_summary(
        ages(snapshot=snap, captures=[lookup_capture(snap.snapshot_id, LIVE_AT)])
    )
    assert "(no age at capture), on all 5 qubits." in summary.splitlines()[1]


def test_verbose_lists_every_entry_exclusion_and_limitation() -> None:
    r = ages()
    text = render_ages(r)
    n_entries = sum(len(g.entries) for g in r.groups)
    assert text.count("; age at capture ") == n_entries
    for e in r.excluded:
        assert e.reason in text
    for line in LIMITATIONS:
        assert f"  - {line}" in text


def test_age_modules_do_not_load_qiskit() -> None:
    code = (
        "import sys; import qivot.domain.ages, qivot.compare.ages, "
        "qivot.services.footprint_age_service, qivot.cli.render_ages, "
        "qivot.adapters.qiskit_ibm.calibration; "
        "print(sorted(m for m in sys.modules if m.split('.')[0] in "
        "('qiskit', 'qiskit_ibm_runtime', 'qiskit_aer')))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        env={"PYTHONPATH": str(SRC.parent)},
    )
    assert out.stdout.strip() == "[]"


def test_existing_identifiers_are_unchanged() -> None:
    from qivot.compare.summary import METHOD as SUMMARY_METHOD
    from qivot.services.compare_service import ENGINE_VERSION
    from qivot.storage.snapshots import SNAPSHOT_DB_SCHEMA_VERSION
    from qivot.storage.sqlite import DB_SCHEMA_VERSION

    assert ComparisonPolicy().version == "qci.compare.v3"
    assert ENGINE_VERSION == "qci.compare.engine.4"
    assert SNAPSHOT_COMPARISON_METHOD_VERSION == "qci.compare.snapshot.1"
    assert RUN_SNAPSHOT_COMPARISON_METHOD_VERSION == "qci.compare.run_snapshot.1"
    assert SUMMARY_METHOD == "qci.summary.magnitude"
    assert SNAPSHOT_DB_SCHEMA_VERSION == 2 and DB_SCHEMA_VERSION == 1


def test_the_support_bundles_the_existing_parts() -> None:
    support = SUPPORT["qiskit_ibm"]
    assert isinstance(support.reader, ibm_calibration.IbmPropertiesCalibrationReader)
    assert isinstance(support.resources, ibm_calibration.IbmSnapshotResourceIndex)
    assert isinstance(support.devices, ibm_calibration.IbmFakeDeviceIndex)
    assert support.mapping_source == "qiskit_ibm FAKE_DEVICE_SOURCES"
    assert set(support.unread_operations) == {"measure", "delay"}
    assert inspect.getmodule(ages_module.footprint_ages) is ages_module


def test_json_round_trips() -> None:
    r = ages()
    assert FootprintAgeReport.model_validate_json(r.model_dump_json()) == r
    assert json.loads(r.model_dump_json())["schema_version"] == 1
