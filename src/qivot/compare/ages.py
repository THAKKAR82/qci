"""Calibration ages for a stored run's footprint in one stored snapshot (M1.6b, ADR 0011).

Two calculated ages per in-scope value, never merged: at capture (the snapshot's first live
capture minus the provider date) and at ``as_of`` (``as_of`` minus the provider date). A value
without a usable date has null ages with a reason, never 0 and never a negative age. Values
the adapter lists as not physical measurements are reported as excluded and get no age.

Provider-neutral: every provider name, parameter and operation comes from the adapter's
``FootprintAgeSupport``. Nothing here judges an age, and no report is stored.
"""

import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from qivot.compare.footprint import footprint_for_run
from qivot.core.hashing import hash_json
from qivot.core.ports import FootprintAgeSupport
from qivot.domain.ages import (
    FOOTPRINT_AGES_METHOD_VERSION,
    AgeEntry,
    AgeGroup,
    AgeReportStatus,
    AgeSnapshotSide,
    AsOfAgeUnavailable,
    AsOfSource,
    CaptureAgeUnavailable,
    ExcludedEntry,
    FootprintAgeReport,
    FootprintCompilationSource,
    FootprintRunSource,
    OldestAge,
    OldestOverall,
    UnavailableResource,
)
from qivot.domain.backend import SnapshotSource
from qivot.domain.comparison import (
    CalibrationValue,
    FootprintCalibration,
    FootprintStatus,
    PhysicalFootprint,
    ResourceKind,
)
from qivot.domain.metric import EvidenceKind, Metric
from qivot.domain.run import Run
from qivot.domain.snapshot import CalibrationSnapshot, DeviceMapping, SnapshotCapture

LIMITATIONS = [
    "Ages are calculated from provider dates. Each date is the provider's timestamp for a "
    "value, shown as given. Qivot cannot check when, or whether, a value was measured.",
    "An age says when the provider dated a value. It does not say how close the value is to "
    "the device's present behavior: an old value can still describe the device, and a recent "
    "one may not.",
    "Ages at capture use the first live capture of this snapshot. Ages as of use the stated "
    "as-of time. The two differ by the same amount for every value and are never combined.",
    "Values that are not physical measurements, such as virtual gates and configured "
    "durations, are listed as excluded, with the list they come from, and have no age.",
    "Stored re-measurement intervals come only from snapshots in this store. Documents that "
    "were not stored are not seen, so an observed interval can be longer than the provider's. "
    "They are not a schedule, and the provider can re-measure at any time.",
    "Relevant hardware means calibration data for the physical resources of the footprint. It "
    "does not mean a parameter is known to affect workload performance.",
    "This report is never stored.",
]
"""ADR 0011 section 9, items 1 to 7, in order."""

LOOKUP_ONLY_REASON = (
    "This snapshot was obtained only by historical lookup. Its captured_at is the request "
    "time, so ages at capture are not reported."
)
LOOKUP_NOTE = (
    "Backfilled history is documents by provider stamp time, not what a user would have seen "
    "at a given time (D21, ADR 0008)."
)
PRESENCE_NOT_CHECKED = (
    "presence could not be checked: this snapshot has no configuration (historical lookup, "
    "D28), so the footprint's qubits and gates were not looked up in the device"
)
NO_ENTRIES = "the footprint has no calibration value that is in scope for ages"
NO_CONFIGURATION_REASON = (
    "this snapshot has no configuration (historical lookup, D28); a target cannot be built from it"
)

AGE_AT_CAPTURE_METHOD = "first live captured_at minus measured_at"
AGE_AT_AS_OF_METHOD = "as_of minus measured_at"

ResourceKey = tuple[ResourceKind, str | None, tuple[int, ...]]
GroupKey = tuple[ResourceKind, str | None, str]


def stamp(value: datetime) -> str:
    """A UTC time to the second, as printed in notes."""
    return value.strftime("%Y-%m-%d %H:%M:%SZ")


def age_report_id(snapshot_id: str, run_id: str, as_of: datetime) -> str:
    return hash_json(
        {
            "as_of": as_of.isoformat(),
            "footprint_source": {"kind": "run", "run_id": run_id},
            "method_version": FOOTPRINT_AGES_METHOD_VERSION,
            "snapshot_id": snapshot_id,
        }
    )


def _seconds(name: str, method: str, later: datetime, earlier: datetime) -> Metric:
    return Metric(
        name=name,
        value=(later - earlier).total_seconds(),
        unit="s",
        kind=EvidenceKind.CALCULATED,
        method=method,
        method_version="1",
    )


def _of_ages(name: str, method: str, value: float) -> Metric:
    return Metric(
        name=name,
        value=value,
        unit="s",
        kind=EvidenceKind.CALCULATED,
        method=method,
        method_version="1",
    )


def snapshot_side(
    snapshot: CalibrationSnapshot, captures: Sequence[SnapshotCapture]
) -> AgeSnapshotSide:
    live = sorted(c.captured_at for c in captures if c.method == "live_capture")
    return AgeSnapshotSide(
        snapshot_id=snapshot.snapshot_id,
        provider=snapshot.provider,
        backend_name=snapshot.backend_name,
        backend_version=snapshot.backend_version,
        content_hash=snapshot.content_hash,
        source=snapshot.source,
        calibrated_at=snapshot.calibrated_at,
        captured_at=snapshot.captured_at,
        first_live_capture_at=live[0] if live else None,
        live_captures=len(live),
        lookup_captures=sum(1 for c in captures if c.method == "historical_lookup"),
    )


# --- entries and groups -------------------------------------------------------------------


def age_entry(
    qubits: tuple[int, ...], value: CalibrationValue, first_live: datetime | None, as_of: datetime
) -> AgeEntry:
    measured = value.calibrated_at
    capture_age: Metric | None = None
    capture_reason: CaptureAgeUnavailable | None = None
    as_of_age: Metric | None = None
    as_of_reason: AsOfAgeUnavailable | None = None
    if measured is None:
        capture_reason, as_of_reason = "no_date", "no_date"
    else:
        if first_live is None:
            capture_reason = "no_live_capture"
        elif measured > first_live:
            capture_reason = "date_after_capture"
        else:
            capture_age = _seconds("age_at_capture", AGE_AT_CAPTURE_METHOD, first_live, measured)
        if measured > as_of:
            as_of_reason = "date_after_as_of"
        else:
            as_of_age = _seconds("age_at_as_of", AGE_AT_AS_OF_METHOD, as_of, measured)
    return AgeEntry(
        qubits=qubits,
        value=value.value,
        unit=value.unit,
        measured_at=measured,
        age_at_capture=capture_age,
        age_at_as_of=as_of_age,
        age_at_capture_unavailable_reason=capture_reason,
        age_at_as_of_unavailable_reason=as_of_reason,
    )


def _oldest(entries: Sequence[AgeEntry], which: str) -> OldestAge | None:
    aged = [
        (e, a)
        for e in entries
        if (a := e.age_at_capture if which == "capture" else e.age_at_as_of) is not None
    ]
    if not aged:
        return None
    top = max(a.value for _, a in aged)
    holders = [e for e, a in aged if a.value == top]
    measured = holders[0].measured_at
    assert measured is not None  # an entry with an age has a date
    return OldestAge(
        age=_of_ages(
            f"oldest_age_at_{which}",
            f"maximum of age_at_{which} over the group's entries",
            top,
        ),
        measured_at=measured,
        resources=sorted({e.qubits for e in holders}),
    )


def _median(entries: Sequence[AgeEntry], which: str) -> Metric | None:
    values = [
        a.value
        for e in entries
        if (a := e.age_at_capture if which == "capture" else e.age_at_as_of) is not None
    ]
    if not values:
        return None
    return _of_ages(
        f"median_age_at_{which}",
        f"statistics.median of age_at_{which} over the group's entries",
        float(statistics.median(values)),
    )


def age_group(
    key: GroupKey, entries: Sequence[AgeEntry], not_reported: Sequence[tuple[int, ...]]
) -> AgeGroup:
    kind, operation, parameter = key
    ordered = sorted(entries, key=lambda e: e.qubits)
    units = {e.unit for e in ordered}
    capture_reasons = [e.age_at_capture_unavailable_reason for e in ordered]
    as_of_reasons = [e.age_at_as_of_unavailable_reason for e in ordered]
    return AgeGroup(
        resource_kind=kind,
        operation=operation,
        parameter=parameter,
        unit=units.pop() if len(units) == 1 else None,
        footprint_resources=len({e.qubits for e in ordered} | set(not_reported)),
        with_age_at_capture=sum(1 for e in ordered if e.age_at_capture is not None),
        with_age_at_as_of=sum(1 for e in ordered if e.age_at_as_of is not None),
        no_date=sum(1 for e in ordered if e.measured_at is None),
        date_after_capture=capture_reasons.count("date_after_capture"),
        date_after_as_of=as_of_reasons.count("date_after_as_of"),
        not_reported=sorted(not_reported),
        entries=ordered,
        oldest_at_capture=_oldest(ordered, "capture"),
        oldest_at_as_of=_oldest(ordered, "as_of"),
        median_at_capture=_median(ordered, "capture"),
        median_at_as_of=_median(ordered, "as_of"),
    )


def oldest_overall(groups: Sequence[AgeGroup]) -> list[OldestOverall]:
    """Every group holding the earliest date among entries with an age at ``as_of``."""
    held = [g for g in groups if g.oldest_at_as_of is not None]
    if not held:
        return []
    earliest = min(g.oldest_at_as_of.measured_at for g in held if g.oldest_at_as_of)
    found = []
    for g in held:
        oldest = g.oldest_at_as_of
        if oldest is None or oldest.measured_at != earliest:
            continue
        holder = next(e for e in g.entries if e.qubits == oldest.resources[0])
        found.append(
            OldestOverall(
                resource_kind=g.resource_kind,
                operation=g.operation,
                parameter=g.parameter,
                resources=oldest.resources,
                measured_at=oldest.measured_at,
                age_at_capture=holder.age_at_capture,
                age_at_as_of=oldest.age,
            )
        )
    return found


# --- selection of the footprint's calibration -----------------------------------------------


@dataclass
class _Split:
    entries: dict[GroupKey, list[AgeEntry]] = field(default_factory=dict)
    reporters: dict[tuple[ResourceKind, str | None], set[tuple[int, ...]]] = field(
        default_factory=dict
    )
    reported: dict[GroupKey, set[tuple[int, ...]]] = field(default_factory=dict)
    excluded: list[ExcludedEntry] = field(default_factory=list)
    unavailable: list[UnavailableResource] = field(default_factory=list)


def split_calibration(
    calibration: FootprintCalibration,
    support: FootprintAgeSupport,
    first_live: datetime | None,
    as_of: datetime,
) -> _Split:
    """Sort every selected value into a group entry or an exclusion, and every resource
    without calibration into the unavailable list."""
    out = _Split()
    index = support.non_measurements

    def add(
        kind: ResourceKind,
        operation: str | None,
        qubits: tuple[int, ...],
        params: list[CalibrationValue],
    ) -> None:
        out.reporters.setdefault((kind, operation), set()).add(qubits)
        for p in params:
            reason = index.reason(operation, p.name)
            if reason is not None:
                out.excluded.append(
                    ExcludedEntry(
                        resource_kind=kind.value,
                        operation=operation,
                        qubits=qubits,
                        parameter=p.name,
                        reason=reason,
                        source=index.source,
                    )
                )
                continue
            key = (kind, operation, p.name)
            out.entries.setdefault(key, []).append(age_entry(qubits, p, first_live, as_of))
            out.reported.setdefault(key, set()).add(qubits)

    for q in calibration.qubits:
        if q.available:
            add(ResourceKind.QUBIT, None, (q.qubit,), list(q.parameters))
        else:
            out.unavailable.append(
                UnavailableResource(
                    resource_kind=ResourceKind.QUBIT,
                    operation=None,
                    qubits=(q.qubit,),
                    note="no calibration entry for this qubit",
                )
            )
    for o in calibration.operations:
        unread = support.unread_operations.get(o.name)
        if unread is not None:
            out.excluded.append(
                ExcludedEntry(
                    resource_kind="operation",
                    operation=o.name,
                    qubits=o.qubits,
                    parameter=None,
                    reason=unread,
                    source=support.reader_source,
                )
            )
        elif o.available:
            add(ResourceKind.OPERATION, o.name, o.qubits, list(o.parameters))
        else:
            out.unavailable.append(
                UnavailableResource(
                    resource_kind=ResourceKind.OPERATION,
                    operation=o.name,
                    qubits=o.qubits,
                    note=o.note,
                )
            )
    out.excluded += [
        ExcludedEntry(
            resource_kind="unscoped",
            operation=None,
            qubits=(),
            parameter=None,
            reason=reason,
            source=support.reader_source,
        )
        for reason in calibration.excluded
    ]
    return out


def _excluded_key(e: ExcludedEntry) -> tuple[str, str, tuple[int, ...], str]:
    return (e.resource_kind, e.operation or "", e.qubits, e.parameter or "")


# --- the report -----------------------------------------------------------------------------


def footprint_ages(
    run: Run,
    snapshot: CalibrationSnapshot,
    captures: Sequence[SnapshotCapture],
    as_of: datetime,
    as_of_source: AsOfSource,
    support_for: Callable[[str], FootprintAgeSupport | None],
) -> FootprintAgeReport:
    """The ages report for ``run``'s footprint in ``snapshot`` at ``as_of`` (aware, UTC)."""
    footprint = footprint_for_run(run)
    side = snapshot_side(snapshot, captures)
    first_live = side.first_live_capture_at
    backend, bs = run.backend, run.backend_snapshot
    support = support_for(snapshot.provider)
    recorded = support.devices.recorded_device(bs) if support and bs else (None, None)
    notes, capture_reason = _timing_notes(side, snapshot, as_of)

    def report(
        status: AgeReportStatus,
        reason: str | None = None,
        *,
        mapping: DeviceMapping | None = None,
        presence_checked: bool = False,
        missing: Sequence[str] = (),
        split: _Split | None = None,
        groups: Sequence[AgeGroup] = (),
    ) -> FootprintAgeReport:
        return _assemble(
            report_id=age_report_id(snapshot.snapshot_id, run.run_id, as_of),
            source=FootprintRunSource(
                run_id=run.run_id,
                provider=backend.provider if backend else None,
                backend_name=backend.name if backend else None,
                snapshot_source=bs.source if bs else None,
                calibrated_at=bs.calibrated_at if bs else None,
                recorded_device=recorded[0],
                device_mapping=mapping,
            ),
            status=status,
            reason=reason,
            as_of=as_of,
            as_of_source=as_of_source,
            side=side,
            footprint=footprint,
            capture_reason=capture_reason,
            notes=notes,
            presence_checked=presence_checked,
            missing=missing,
            split=split,
            groups=groups,
        )

    # 1. The run must name a backend of the snapshot's provider.
    if backend is None:
        return report(AgeReportStatus.UNAVAILABLE, f"run {run.run_id} has no backend")
    if backend.provider != snapshot.provider:
        return report(
            AgeReportStatus.NOT_APPLICABLE,
            f"run {run.run_id} is on {backend.name} of provider {backend.provider}, and "
            f"snapshot {snapshot.snapshot_id} is of {snapshot.backend_name} of provider "
            f"{snapshot.provider}; ages are reported only for a footprint of the same device",
        )
    if support is None:
        return report(
            AgeReportStatus.UNAVAILABLE,
            f"no footprint age support for provider {snapshot.provider!r}",
        )

    # 2. Same device, or a fake listed against this device in the adapter's explicit mapping.
    mapping: DeviceMapping | None = None
    if backend.name != snapshot.backend_name:
        device = support.devices.device_for(backend.name)
        refused = (
            f"run {run.run_id} is on {backend.name} and snapshot {snapshot.snapshot_id} is of "
            f"{snapshot.backend_name}; ages are reported only for a footprint of the same "
            "device, or of a fake listed against it"
        )
        if device is None:
            return report(
                AgeReportStatus.NOT_APPLICABLE,
                f"{refused} ({backend.name} has no entry in {support.mapping_source}; no device "
                "name is derived from a fake's name)",
            )
        mapping = DeviceMapping(fake=backend.name, device=device, source=support.mapping_source)
        if device != snapshot.backend_name:
            return report(
                AgeReportStatus.NOT_APPLICABLE,
                f"{refused} ({support.mapping_source} lists {backend.name} against {device}, "
                f"not {snapshot.backend_name})",
                mapping=mapping,
            )
        if recorded[0] != device:
            return report(
                AgeReportStatus.NOT_APPLICABLE,
                f"the run's recorded calibration names {recorded[0] or 'no device'}, not the "
                f"mapped device {device}",
                mapping=mapping,
            )
        notes.insert(
            0, f"{backend.name} is the fake built from {device} calibration ({mapping.source})"
        )
    if bs is not None and bs.source is SnapshotSource.STATIC_FAKE:
        calibrated = bs.calibrated_at.strftime("%Y-%m-%d") if bs.calibrated_at else "date unknown"
        notes.insert(
            1 if mapping else 0,
            f"This footprint was chosen when compiling for {backend.name}, whose layout stage "
            f"read the fake's frozen calibration (calibrated {calibrated}). A compilation for "
            f"{snapshot.backend_name} now can choose other qubits. The ages describe these "
            "qubits only.",
        )

    # 3. The footprint.
    if footprint.status is not FootprintStatus.AVAILABLE:
        return report(
            AgeReportStatus.UNAVAILABLE,
            f"footprint of run {run.run_id} {footprint.status.value}: {footprint.reason}",
            mapping=mapping,
        )
    qubits = sorted(set(footprint.qubits))
    operations = sorted({(op.name, op.qubits) for op in footprint.operations})

    # 4. Presence in the device, for a footprint compiled for another backend.
    presence_checked = False
    if mapping is not None:
        if support.resources.has_configuration(snapshot):
            presence_checked = True
            missing = support.resources.missing_resources(snapshot, qubits, operations)
            if missing:
                return report(
                    AgeReportStatus.NOT_APPLICABLE,
                    f"footprint resources missing from snapshot {snapshot.snapshot_id} of "
                    f"{snapshot.backend_name}: {', '.join(missing)}",
                    mapping=mapping,
                    presence_checked=True,
                    missing=missing,
                )
        else:
            notes.append(PRESENCE_NOT_CHECKED)

    # 5. Ages.
    status, reason, split, groups = _select_ages(
        snapshot, qubits, operations, support, first_live, as_of
    )
    return report(
        status,
        reason,
        mapping=mapping,
        presence_checked=presence_checked,
        split=split,
        groups=groups,
    )


# --- shared by both footprint sources --------------------------------------------------------


def _timing_notes(
    side: AgeSnapshotSide, snapshot: CalibrationSnapshot, as_of: datetime
) -> tuple[list[str], str | None]:
    """Notes on how ``as_of`` relates to the snapshot's times, and the report-level reason
    when there is no age at capture."""
    first_live = side.first_live_capture_at
    notes: list[str] = []
    capture_reason: str | None = None
    if first_live is None:
        capture_reason = LOOKUP_ONLY_REASON
        if side.lookup_captures:
            notes.append(LOOKUP_NOTE)
    else:
        if as_of < first_live:
            notes.append(
                f"as of {stamp(as_of)} is before this snapshot's first live capture "
                f"({stamp(first_live)}): ages as of describe a document Qivot had not read at "
                "that time"
            )
    if snapshot.calibrated_at is not None and as_of < snapshot.calibrated_at:
        notes.append(
            f"as of {stamp(as_of)} is before this snapshot's calibrated_at "
            f"({stamp(snapshot.calibrated_at)}): the document was not yet stamped at that time"
        )
    return notes, capture_reason


def _select_ages(
    snapshot: CalibrationSnapshot,
    qubits: Sequence[int],
    operations: Sequence[tuple[str, tuple[int, ...]]],
    support: FootprintAgeSupport,
    first_live: datetime | None,
    as_of: datetime,
) -> tuple[AgeReportStatus, str | None, _Split, list[AgeGroup]]:
    """The groups of an available footprint's calibration in the snapshot, and the status."""
    view = support.resources.backend_snapshot(snapshot)
    split = split_calibration(
        support.reader.select(view, qubits, operations), support, first_live, as_of
    )
    groups = sorted(
        (
            age_group(
                key,
                entries,
                sorted(split.reporters[(key[0], key[1])] - split.reported[key]),
            )
            for key, entries in split.entries.items()
        ),
        key=lambda g: (g.resource_kind.value, g.operation or "", g.parameter),
    )
    if not groups:
        return AgeReportStatus.UNAVAILABLE, NO_ENTRIES, split, groups
    gaps = split.unavailable or any(
        g.not_reported or g.with_age_at_as_of < len(g.entries) for g in groups
    )
    status = AgeReportStatus.PARTIAL if gaps else AgeReportStatus.COMPLETE
    return status, None, split, groups


def _assemble(
    *,
    report_id: str,
    source: FootprintRunSource | FootprintCompilationSource,
    status: AgeReportStatus,
    reason: str | None,
    as_of: datetime,
    as_of_source: AsOfSource,
    side: AgeSnapshotSide,
    footprint: PhysicalFootprint,
    capture_reason: str | None,
    notes: list[str],
    presence_checked: bool = False,
    missing: Sequence[str] = (),
    split: _Split | None = None,
    groups: Sequence[AgeGroup] = (),
) -> FootprintAgeReport:
    first_live = side.first_live_capture_at
    return FootprintAgeReport(
        age_report_id=report_id,
        method_version=FOOTPRINT_AGES_METHOD_VERSION,
        status=status,
        reason=reason,
        as_of=as_of,
        as_of_source=as_of_source,
        snapshot=side,
        footprint_source=source,
        presence_checked=presence_checked,
        missing_resources=list(missing),
        footprint=footprint,
        capture_to_as_of=None
        if first_live is None
        else _seconds("capture_to_as_of", "as_of minus first live captured_at", as_of, first_live),
        age_at_capture_unavailable_reason=capture_reason,
        groups=list(groups),
        oldest_overall=oldest_overall(groups),
        excluded=sorted(split.excluded, key=_excluded_key) if split else [],
        unavailable_resources=sorted(
            split.unavailable,
            key=lambda u: (u.resource_kind.value, u.operation or "", u.qubits),
        )
        if split
        else [],
        notes=notes,
        limitations=LIMITATIONS,
    )


# --- pre-flight: a footprint from one offline compilation (M1.6d) ---------------------------


def preflight_report_id(
    snapshot_id: str, source: FootprintCompilationSource, as_of: datetime
) -> str:
    """Like ``age_report_id``, over the compilation source without the workload's local path,
    so the same file, settings and versions give the same ID wherever the file is."""
    return hash_json(
        {
            "as_of": as_of.isoformat(),
            "footprint_source": source.model_dump(
                mode="json", exclude={"workload": {"source_path"}}
            ),
            "method_version": FOOTPRINT_AGES_METHOD_VERSION,
            "snapshot_id": snapshot_id,
        }
    )


def compilation_notes(source: FootprintCompilationSource) -> list[str]:
    """The compilation note of ADR 0011 section 7 with the stages not applied (amendment f),
    and the chosen-seed note when Qivot chose the seed. None without a compilation."""
    transpiled = source.transpiled
    if transpiled is None:
        return []
    seed = source.compile_config.seed_transpiler
    note = (
        "These qubits were chosen by one offline compilation against this snapshot's "
        f"configuration and error rates, with transpiler seed {seed} and optimization level "
        f"{source.compile_config.optimization_level}, using {transpiled.compiler.name} "
        f"{transpiled.compiler.version}. A later compilation, by Qivot or by the provider's "
        "service, with other seeds, settings, software versions or calibration, can choose "
        "other qubits. Nothing was executed."
    )
    if source.target.stages_not_applied:
        note += f" Not applied: {'; '.join(source.target.stages_not_applied)}."
    notes = [note]
    if source.seed_transpiler_source == "chosen":
        notes.append(
            f"No transpiler seed was given, so Qivot chose {seed}. Use --seed-transpiler "
            f"{seed} to repeat this compilation."
        )
    return notes


def preflight_ages(
    source: FootprintCompilationSource,
    footprint: PhysicalFootprint,
    snapshot: CalibrationSnapshot,
    captures: Sequence[SnapshotCapture],
    as_of: datetime,
    as_of_source: AsOfSource,
    support: FootprintAgeSupport | None,
) -> FootprintAgeReport:
    """The ages report for a pre-flight footprint, compiled against a target built from
    ``snapshot`` itself, so the device is the snapshot's and no presence check is needed.
    ``source.transpiled`` is None when no target could be built: the snapshot has no
    configuration (section 7)."""
    side = snapshot_side(snapshot, captures)
    first_live = side.first_live_capture_at
    notes, capture_reason = _timing_notes(side, snapshot, as_of)
    notes = compilation_notes(source) + notes

    def report(
        status: AgeReportStatus,
        reason: str | None = None,
        split: _Split | None = None,
        groups: Sequence[AgeGroup] = (),
    ) -> FootprintAgeReport:
        return _assemble(
            report_id=preflight_report_id(snapshot.snapshot_id, source, as_of),
            source=source,
            status=status,
            reason=reason,
            as_of=as_of,
            as_of_source=as_of_source,
            side=side,
            footprint=footprint,
            capture_reason=capture_reason,
            notes=notes,
            split=split,
            groups=groups,
        )

    if support is None:
        return report(
            AgeReportStatus.UNAVAILABLE,
            f"no footprint age support for provider {snapshot.provider!r}",
        )
    if source.transpiled is None:
        return report(AgeReportStatus.UNAVAILABLE, NO_CONFIGURATION_REASON)
    if footprint.status is not FootprintStatus.AVAILABLE:
        return report(
            AgeReportStatus.UNAVAILABLE,
            f"footprint of the pre-flight compilation {footprint.status.value}: {footprint.reason}",
        )
    qubits = sorted(set(footprint.qubits))
    operations = sorted({(op.name, op.qubits) for op in footprint.operations})
    status, reason, split, groups = _select_ages(
        snapshot, qubits, operations, support, first_live, as_of
    )
    return report(status, reason, split, groups)
