"""Evaluation of calibration checks (M2a, ADR 0013): pure functions, no store access.

The snapshot is chosen from list items and captures, never from raw payloads (amendment f).
A check reads a ``FootprintAgeReport`` built without stored intervals: values and ages are the
ages report's, so nothing here reads measurement history. Outcomes follow the three-valued
rules of ADR 0013, section g: a known value beyond the limit gives "met"; "not met" needs at
least one matching resource and a usable value (or age) for every one; otherwise the check
could not be evaluated. Limits are strict, and nothing matched is never "not met"
(amendment a).
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from qivot.compare.ages import NO_ENTRIES
from qivot.core.hashing import hash_json
from qivot.domain.ages import (
    AgeEntry,
    AgeGroup,
    AgeReportStatus,
    FootprintAgeReport,
    FootprintRunSource,
)
from qivot.domain.checks import (
    CALIBRATION_AGE_METHOD,
    CALIBRATION_VALUE_METHOD,
    CHECK_POLICY_VERSION,
    METHOD_VERSION,
    NO_LIMIT,
    CalibrationAgeCheck,
    CalibrationCheck,
    CalibrationValueCheck,
    CheckFootprint,
    CheckOutcome,
    CheckResult,
    CheckSnapshot,
    CheckSummary,
    NoLimit,
    OutcomeCount,
    ReportedExtreme,
    ResourceReading,
)
from qivot.domain.comparison import FootprintStatus, OperationRef, ResourceKind
from qivot.domain.metric import EvidenceKind, Metric
from qivot.domain.snapshot import SnapshotCapture, SnapshotListItem

SNAPSHOT_CHOICE_METHOD = "qivot.check.snapshot_choice"
SECONDS_PER_HOUR = 3600


def unit_label(unit: str | None) -> str:
    """A unit as written: ``"us"``, or ``"" (no unit)`` for none."""
    return f'"{unit}"' if unit else '"" (no unit)'


def duration(seconds: float) -> str:
    """Hours, minutes and seconds, rounded down to the second, without trailing zero parts:
    ``5 min``, ``48 h 5 min``, ``26 h 0 min 1 s``."""
    hours, rest = divmod(int(seconds), SECONDS_PER_HOUR)
    minutes, secs = divmod(rest, 60)
    parts = []
    if hours:
        parts.append(f"{hours} h")
    if minutes or (hours and secs):
        parts.append(f"{minutes} min")
    if secs or not parts:
        parts.append(f"{secs} s")
    return " ".join(parts)


def stamp(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def number(value: int | float) -> str:
    """The shortest text that reads back as the same float."""
    return repr(value)


def resource_label(kind: ResourceKind, operation: str | None, qubits: Sequence[int]) -> str:
    if kind is ResourceKind.QUBIT:
        return f"qubit {qubits[0]}"
    return f"{operation}({','.join(str(q) for q in qubits)})"


# --- the snapshot ----------------------------------------------------------------------------


@dataclass(frozen=True)
class SnapshotChoice:
    item: SnapshotListItem
    live_at: datetime
    """The newest live capture of the chosen snapshot at or before ``as_of``."""


def choose_snapshot(
    device: str,
    items: Sequence[SnapshotListItem],
    captures: Mapping[str, Sequence[SnapshotCapture]],
    as_of: datetime,
) -> SnapshotChoice | str:
    """The device's snapshot with the newest live capture at or before ``as_of``, or the
    reason there is none. Lookup captures are never used (ADR 0013, section b). Ties are
    ordered by snapshot ID, the larger first."""
    if not items:
        return f"no snapshot of {device} is stored"
    best: SnapshotChoice | None = None
    later: list[datetime] = []
    lookups = 0
    for item in items:
        for capture in captures.get(item.snapshot_id, ()):
            if capture.method != "live_capture":
                lookups += 1
            elif capture.captured_at > as_of:
                later.append(capture.captured_at)
            elif best is None or (capture.captured_at, item.snapshot_id) > (
                best.live_at,
                best.item.snapshot_id,
            ):
                best = SnapshotChoice(item, capture.captured_at)
    if best is not None:
        return best
    if not later:
        return (
            f"the {len(items)} stored snapshot(s) of {device} were reached only by historical "
            f"lookup ({lookups} lookup(s)); a lookup's capture time is a request time, so no "
            "lookup is used"
        )
    return (
        f"no live capture of {device} at or before as of {stamp(as_of)}; the earliest live "
        f"capture is from {stamp(min(later))}"
    )


def check_snapshot(
    choice: SnapshotChoice, as_of: datetime, max_age: int | NoLimit
) -> CheckSnapshot:
    item = choice.item
    return CheckSnapshot(
        snapshot_id=item.snapshot_id,
        provider=item.provider,
        backend_name=item.backend_name,
        calibrated_at=item.calibrated_at,
        newest_live_capture_at=choice.live_at,
        capture_to_as_of=Metric(
            name="capture_to_as_of",
            value=(as_of - choice.live_at).total_seconds(),
            unit="s",
            kind=EvidenceKind.CALCULATED,
            method=SNAPSHOT_CHOICE_METHOD,
            method_version=METHOD_VERSION,
        ),
        max_age_hours=max_age,
    )


def snapshot_too_old(snapshot: CheckSnapshot, device: str) -> str | None:
    """The reason the snapshot is not used, or None. Exactly at the limit is still used."""
    limit = snapshot.max_age_hours
    age = snapshot.capture_to_as_of.value
    if limit == NO_LIMIT or age <= int(limit) * SECONDS_PER_HOUR:
        return None
    return (
        f"the newest live capture of {device}, of snapshot {snapshot.snapshot_id}, is from "
        f"{stamp(snapshot.newest_live_capture_at)}, {duration(age)} before as of; the stated "
        f"limit is {limit} h"
    )


# --- the condition ---------------------------------------------------------------------------


def _target(check: CalibrationCheck) -> str:
    return f"{check.operation} {check.parameter}" if check.operation else f"qubit {check.parameter}"


def condition(check: CalibrationCheck) -> str:
    if isinstance(check, CalibrationValueCheck):
        side = "above" if check.when == "any_above" else "below"
        unit = f"in unit {unit_label(check.unit)}"
        text = f"any {_target(check)} of the footprint {side} {number(check.limit)}, {unit}"
    else:
        text = (
            f"any {_target(check)} of the footprint dated more than {check.older_than_hours} h "
            "before as of"
        )
    limit = check.snapshot_max_age_hours
    snap = (
        f"the newest live capture of {check.device} at most {limit} h before as of"
        if limit != NO_LIMIT
        else f"the newest live capture of {check.device}, at any age"
    )
    return f"{text}; snapshot: {snap}"


def _footprint(report: FootprintAgeReport) -> CheckFootprint:
    source = report.footprint_source
    assert isinstance(source, FootprintRunSource)
    ops = sorted({(op.name, op.qubits) for op in report.footprint.operations})
    return CheckFootprint(
        run_id=source.run_id,
        backend_name=source.backend_name,
        qubits=sorted(set(report.footprint.qubits)),
        operations=[OperationRef(name=n, qubits=q) for n, q in ops],
        mapped_device=source.device_mapping.device if source.device_mapping else None,
        mapping_source=source.device_mapping.source if source.device_mapping else None,
        presence_checked=report.presence_checked,
    )


def _available(report: FootprintAgeReport) -> list[str]:
    """Per resource kind of the footprint, the parameters the snapshot reports for it."""
    params: dict[tuple[str, str | None], set[str]] = {}
    for g in report.groups:
        params.setdefault((g.resource_kind.value, g.operation), set()).add(g.parameter)
    excluded: dict[tuple[str, str | None], set[str]] = {}
    for e in report.excluded:
        if e.resource_kind != "unscoped":
            name = e.parameter if e.parameter is not None else "all"
            excluded.setdefault((e.resource_kind, e.operation), set()).add(name)
    keys: list[tuple[str, str | None]] = [("qubit", None)] if report.footprint.qubits else []
    keys += sorted({("operation", op.name) for op in report.footprint.operations})
    lines = []
    for key in keys:
        label = "qubit (no operation)" if key[1] is None else f"operation {key[1]}"
        found = sorted(params.get(key, set()))
        out = sorted(excluded.get(key, set()))
        parts = [", ".join(found) if found else "no parameter read"]
        if out:
            parts.append(f"excluded: {', '.join(out)}")
        lines.append(f"{label}: {'; '.join(parts)}")
    return lines


def _resources(
    report: FootprintAgeReport, kind: ResourceKind, operation: str | None
) -> list[tuple[int, ...]]:
    if kind is ResourceKind.QUBIT:
        return [(q,) for q in sorted(set(report.footprint.qubits))]
    return sorted({op.qubits for op in report.footprint.operations if op.name == operation})


def _excluded(
    report: FootprintAgeReport, kind: ResourceKind, operation: str | None, parameter: str
) -> str | None:
    for e in report.excluded:
        if (
            e.resource_kind == kind.value
            and e.operation == operation
            and e.parameter in (parameter, None)
        ):
            return f"{e.reason} ({e.source})"
    return None


def _value_reading(
    check: CalibrationValueCheck, e: AgeEntry, kind: ResourceKind
) -> ResourceReading:
    reason: str | None = None
    beyond: bool | None = None
    value = e.value
    if value is None:
        reason = "no value: the provider gives none, or one that is not a finite number"
    elif isinstance(value, str):
        reason = f"text value {value!r}; a text value is never converted"
    elif not math.isfinite(value):
        reason = f"value {value} is not a finite number"
    elif (e.unit or "") != check.unit:
        reason = (
            f"the provider's unit is {unit_label(e.unit)} and the file states "
            f"{unit_label(check.unit)}; units are never converted"
        )
    else:
        beyond = value > check.limit if check.when == "any_above" else value < check.limit
    return _reading(check, e, kind, beyond, reason)


def _age_reading(check: CalibrationAgeCheck, e: AgeEntry, kind: ResourceKind) -> ResourceReading:
    reason: str | None = None
    beyond: bool | None = None
    if e.age_at_as_of is None:
        reason = {
            "no_date": "the provider gives no date for this value",
            "date_after_as_of": "the provider's date is after as of",
        }.get(e.age_at_as_of_unavailable_reason or "", "no age at as of")
    else:
        beyond = e.age_at_as_of.value > check.older_than_hours * SECONDS_PER_HOUR
    return _reading(check, e, kind, beyond, reason)


def _reading(
    check: CalibrationCheck,
    e: AgeEntry,
    kind: ResourceKind,
    beyond: bool | None,
    reason: str | None,
) -> ResourceReading:
    return ResourceReading(
        resource_kind=kind,
        operation=check.operation,
        qubits=e.qubits,
        value=e.value,
        unit=e.unit,
        measured_at=e.measured_at,
        age_at_as_of=e.age_at_as_of,
        beyond_limit=beyond,
        unusable_reason=reason,
    )


def _missing(
    check: CalibrationCheck, kind: ResourceKind, qubits: tuple[int, ...], reason: str
) -> ResourceReading:
    return ResourceReading(
        resource_kind=kind,
        operation=check.operation,
        qubits=qubits,
        value=None,
        unit=None,
        measured_at=None,
        age_at_as_of=None,
        beyond_limit=None,
        unusable_reason=reason,
    )


def _readings(
    check: CalibrationCheck, report: FootprintAgeReport, group: AgeGroup, kind: ResourceKind
) -> list[ResourceReading]:
    entries: dict[tuple[int, ...], list[AgeEntry]] = {}
    for e in group.entries:
        entries.setdefault(e.qubits, []).append(e)
    unavailable = {
        u.qubits: u.note
        for u in report.unavailable_resources
        if u.resource_kind is kind and u.operation == check.operation
    }
    readings = []
    for qubits in _resources(report, kind, check.operation):
        if qubits in entries:
            for e in entries[qubits]:
                readings.append(
                    _value_reading(check, e, kind)
                    if isinstance(check, CalibrationValueCheck)
                    else _age_reading(check, e, kind)
                )
        elif qubits in unavailable:
            note = unavailable[qubits] or "no calibration entry"
            readings.append(_missing(check, kind, qubits, f"no calibration entry: {note}"))
        else:
            readings.append(
                _missing(check, kind, qubits, f"the provider does not report {check.parameter}")
            )
    return readings


ResourceState = Literal["beyond", "within", "unusable"]


def resource_states(readings: Sequence[ResourceReading]) -> dict[tuple[int, ...], ResourceState]:
    """Per distinct resource: ``beyond`` if any entry is beyond the limit; otherwise
    ``within`` if every entry is usable; otherwise ``unusable``."""
    states: dict[tuple[int, ...], ResourceState] = {}
    for r in readings:
        old = states.get(r.qubits)
        new: ResourceState = (
            "beyond" if r.beyond_limit else "within" if r.beyond_limit is False else "unusable"
        )
        if old == "beyond" or (old == "unusable" and new == "within"):
            continue
        states[r.qubits] = new
    return states


def reported_extreme(
    check: CalibrationCheck, readings: Sequence[ResourceReading]
) -> ReportedExtreme | None:
    """The largest value (any_above), smallest value (any_below) or oldest age over the usable
    entries, with every resource holding it; None when no entry is usable."""
    usable = [r for r in readings if r.beyond_limit is not None]
    if not usable:
        return None
    covers: Literal["all_matching_resources", "resources_with_usable_value"] = (
        "all_matching_resources" if len(usable) == len(readings) else "resources_with_usable_value"
    )
    covered = len({r.qubits for r in usable})
    if isinstance(check, CalibrationValueCheck):
        values = [(float(r.value), r) for r in usable if isinstance(r.value, float | int)]
        pick = max if check.when == "any_above" else min
        target = pick(v for v, _ in values)
        return ReportedExtreme(
            which="largest_value" if check.when == "any_above" else "smallest_value",
            value=target,
            unit=check.unit,
            age_at_as_of=None,
            measured_at=None,
            resources=sorted({r.qubits for v, r in values if v == target}),
            covers=covers,
            resources_covered=covered,
        )
    aged = [(r.age_at_as_of, r) for r in usable if r.age_at_as_of is not None]
    oldest = max(m.value for m, _ in aged)
    holders = [(m, r) for m, r in aged if m.value == oldest]
    return ReportedExtreme(
        which="oldest_age",
        value=None,
        unit=None,
        age_at_as_of=holders[0][0],
        measured_at=holders[0][1].measured_at,
        resources=sorted({r.qubits for _, r in holders}),
        covers=covers,
        resources_covered=covered,
    )


@dataclass(frozen=True)
class Evaluation:
    outcome: CheckOutcome
    footprint: CheckFootprint | None
    watched: list[tuple[int, ...]]
    readings: list[ResourceReading]
    reasons: list[str]
    available: list[str]
    notes: list[str]


def evaluate(check: CalibrationCheck, report: FootprintAgeReport) -> Evaluation:
    """The outcome of one calibration check over an ages report of its footprint run in the
    chosen snapshot."""
    not_evaluated = CheckOutcome.NOT_EVALUATED
    usable_footprint = report.footprint.status is FootprintStatus.AVAILABLE
    if report.status is AgeReportStatus.NOT_APPLICABLE or (
        report.status is AgeReportStatus.UNAVAILABLE and report.reason != NO_ENTRIES
    ):
        footprint = _footprint(report) if usable_footprint else None
        return Evaluation(not_evaluated, footprint, [], [], [str(report.reason)], [], report.notes)
    footprint = _footprint(report)
    kind = ResourceKind.QUBIT if check.operation is None else ResourceKind.OPERATION
    target = "qubit" if check.operation is None else f"operation {check.operation}"
    resources = _resources(report, kind, check.operation)
    excluded = _excluded(report, kind, check.operation, check.parameter)
    if excluded is not None:
        reason = f"{target} {check.parameter} is excluded: {excluded}"
        return Evaluation(not_evaluated, footprint, resources, [], [reason], [], report.notes)
    groups = [
        g
        for g in report.groups
        if g.resource_kind is kind
        and g.operation == check.operation
        and g.parameter == check.parameter
    ]
    if not resources or not groups:
        asked = f"{target}, parameter {check.parameter}"
        reason = (
            f"nothing matched: the footprint of run {footprint.run_id} uses no operation "
            f"{check.operation}"
            if not resources
            else f"nothing matched: no footprint resource reports {asked}"
        )
        return Evaluation(
            not_evaluated,
            footprint,
            resources,
            [],
            [f"{reason} (asked for: {asked})"],
            _available(report),
            report.notes,
        )
    readings = _readings(check, report, groups[0], kind)
    if any(r.beyond_limit for r in readings):
        outcome = CheckOutcome.MET
        reasons: list[str] = []
    elif all(r.beyond_limit is not None for r in readings):
        outcome = CheckOutcome.NOT_MET
        reasons = []
    else:
        outcome = not_evaluated
        what = "value" if isinstance(check, CalibrationValueCheck) else "age"
        states = resource_states(readings)
        unusable = sum(1 for s in states.values() if s == "unusable")
        reasons = [
            f"{unusable} of {len(states)} matching resources have an entry without a usable "
            f"{what}, and no known {what} is beyond the limit"
        ]
    return Evaluation(outcome, footprint, resources, readings, reasons, [], report.notes)


def result(
    check: CalibrationCheck,
    outcome: CheckOutcome,
    *,
    snapshot: CheckSnapshot | None = None,
    footprint: CheckFootprint | None = None,
    watched: Sequence[tuple[int, ...]] = (),
    readings: Sequence[ResourceReading] = (),
    reasons: Sequence[str] = (),
    available: Sequence[str] = (),
    notes: Sequence[str] = (),
) -> CheckResult:
    value = isinstance(check, CalibrationValueCheck)
    states = resource_states(readings)
    return CheckResult(
        name=check.name,
        kind=check.kind,
        method=CALIBRATION_VALUE_METHOD if value else CALIBRATION_AGE_METHOD,
        method_version=METHOD_VERSION,
        outcome=outcome,
        condition=condition(check),
        device=check.device,
        footprint_run=check.footprint_run,
        operation=check.operation,
        parameter=check.parameter,
        unit=check.unit if isinstance(check, CalibrationValueCheck) else None,
        when=check.when if isinstance(check, CalibrationValueCheck) else None,
        limit=check.limit if isinstance(check, CalibrationValueCheck) else None,
        older_than_hours=check.older_than_hours if isinstance(check, CalibrationAgeCheck) else None,
        snapshot_max_age_hours=check.snapshot_max_age_hours,
        snapshot=snapshot,
        footprint=footprint,
        watched_resources=sorted(watched),
        matching_resources=len(states),
        beyond_limit=sum(1 for s in states.values() if s == "beyond"),
        within_limit=sum(1 for s in states.values() if s == "within"),
        without_usable=sum(1 for s in states.values() if s == "unusable"),
        extreme=reported_extreme(check, readings),
        readings=list(readings),
        reasons=list(reasons),
        available=list(available),
        notes=list(notes),
    )


def summarize(results: Sequence[CheckResult]) -> CheckSummary:
    def count(outcome: CheckOutcome) -> OutcomeCount:
        names = [r.name for r in results if r.outcome is outcome]
        return OutcomeCount(count=len(names), checks=names)

    return CheckSummary(
        met=count(CheckOutcome.MET),
        not_met=count(CheckOutcome.NOT_MET),
        not_evaluated=count(CheckOutcome.NOT_EVALUATED),
    )


def check_report_id(file_sha256: str, as_of: datetime, results: Sequence[CheckResult]) -> str:
    return hash_json(
        {
            "policy_version": CHECK_POLICY_VERSION,
            "file_sha256": file_sha256,
            "as_of": as_of.isoformat(),
            "checks": [
                {
                    "name": r.name,
                    "snapshot_id": r.snapshot.snapshot_id if r.snapshot else None,
                }
                for r in results
            ],
        }
    )
