"""Calibration ages of a footprint's values in one stored snapshot (M1.6, ADR 0011).

A report states ages; it does not judge them. Every age is a calculated ``Metric`` in seconds.
An age that cannot be calculated is null with a reason, never 0 and never negative. Reports
are never stored, so no upcast exists.
"""

from enum import StrEnum
from typing import Literal

from pydantic import AwareDatetime, Field, NonNegativeInt, PositiveInt

from qivot.domain.backend import SnapshotSource
from qivot.domain.base import DomainModel
from qivot.domain.circuit import CompileConfig, CompilerInfo
from qivot.domain.comparison import PhysicalFootprint, ResourceKind
from qivot.domain.metric import Metric
from qivot.domain.provenance import WorkloadSource
from qivot.domain.snapshot import DeviceMapping

FOOTPRINT_AGES_METHOD_VERSION = "qivot.footprint_ages.1"
"""Covers the age definitions, the exclusion list, the status rules, the median definition and
the stored-interval rules with their minimum of 4 dates (ADR 0011, section 8). Hashed into
``age_report_id``."""

PREFLIGHT_METHOD_VERSION = "qivot.footprint_ages.preflight.1"
"""Covers the target-building options and the compilation rules of a pre-flight footprint
(ADR 0011, section 7, with amendment f). Recorded in ``FootprintCompilationSource``."""

MINIMUM_DATES = 4
"""Distinct measurement dates a series needs for interval figures (ADR 0011, section 3). A
constant of the method version, not a user option."""

AsOfSource = Literal["given", "now"]
CaptureAgeUnavailable = Literal["no_date", "date_after_capture", "no_live_capture"]
AsOfAgeUnavailable = Literal["no_date", "date_after_as_of"]
ExcludedKind = Literal["qubit", "operation", "unscoped"]


class AgeReportStatus(StrEnum):
    COMPLETE = "complete"
    """Footprint available, and every in-scope entry has an age at ``as_of``."""
    PARTIAL = "partial"
    """Footprint available, and an entry has no age at ``as_of``, a parameter is not reported,
    or a resource has no calibration entry."""
    UNAVAILABLE = "unavailable"
    """No footprint, or no in-scope entry at all."""
    NOT_APPLICABLE = "not_applicable"
    """The footprint and the snapshot are for different devices, or a footprint resource is
    missing from the snapshot's device."""


class AgeSnapshotSide(DomainModel):
    snapshot_id: str
    provider: str
    backend_name: str
    backend_version: str | None
    content_hash: str
    source: SnapshotSource
    calibrated_at: AwareDatetime | None
    captured_at: AwareDatetime
    """When Qivot first stored this content, by any capture method."""
    first_live_capture_at: AwareDatetime | None
    """The earliest ``live_capture`` of this snapshot; None when it was only looked up."""
    live_captures: NonNegativeInt
    lookup_captures: NonNegativeInt


class FootprintRunSource(DomainModel):
    """A stored run whose physical footprint selects the resources."""

    kind: Literal["run"] = "run"
    run_id: str
    provider: str | None
    backend_name: str | None
    snapshot_source: SnapshotSource | None
    calibrated_at: AwareDatetime | None
    """The run's stored calibration date (a fake's frozen calibration). Not used in ages."""
    recorded_device: str | None
    device_mapping: DeviceMapping | None = None


class PreflightTarget(DomainModel):
    """How the adapter built the transpiler target from the snapshot's stored payloads."""

    builder: str
    """The installed function that built the target, as the adapter names it."""
    options: dict[str, bool]
    """The builder's options, fixed in the adapter."""
    stages_not_applied: list[str]
    """Provider-specific compilation stages that a provider backend would add and this
    compilation did not apply, as the adapter states them (amendment f)."""


class PreflightTranspiled(DomainModel):
    """What one offline compilation produced. The OpenQASM 3 itself is not kept; its hash is."""

    compiler: CompilerInfo
    qasm3_sha256: str | None
    qasm3_error: str | None
    depth: NonNegativeInt
    two_qubit_gate_count: NonNegativeInt
    op_counts: dict[str, NonNegativeInt]


class FootprintCompilationSource(DomainModel):
    """A footprint from one offline compilation of a workload against a target built from the
    snapshot itself (pre-flight, ADR 0011 section 7). Nothing was executed."""

    kind: Literal["compilation"] = "compilation"
    method_version: str
    provider: str
    backend_name: str
    """The snapshot's device: the target was built from the snapshot."""
    workload: WorkloadSource
    compile_config: CompileConfig
    seed_transpiler_source: Literal["given", "chosen"]
    packages: dict[str, str | None]
    """Installed versions of the provider packages used to build the target and compile."""
    target: PreflightTarget
    transpiled: PreflightTranspiled | None
    """None when no compilation was done (the snapshot has no configuration)."""


class AgeEntry(DomainModel):
    """One in-scope value of one footprint resource."""

    qubits: tuple[int, ...]
    value: float | str | None
    """As the provider gave it. None means unavailable, never zero."""
    unit: str | None
    measured_at: AwareDatetime | None
    age_at_capture: Metric | None
    age_at_as_of: Metric | None
    age_at_capture_unavailable_reason: CaptureAgeUnavailable | None
    age_at_as_of_unavailable_reason: AsOfAgeUnavailable | None


class OldestAge(DomainModel):
    """The largest age of one kind in a group, its date, and every resource holding it."""

    age: Metric
    measured_at: AwareDatetime
    resources: list[tuple[int, ...]]
    """All resources with this date, sorted; none is picked over another."""


class HistoryWindow(DomainModel):
    """The stored snapshots read for intervals: those whose ``calibrated_at`` is from
    ``start`` (inclusive) to ``end`` (``as_of``, inclusive). ``days`` and ``start`` are None
    when all stored history up to ``as_of`` is read (amendment e)."""

    days: PositiveInt | None
    start: AwareDatetime | None
    end: AwareDatetime


class IntervalSeries(DomainModel):
    """The distinct dates of one footprint resource's parameter in the stored snapshots read.

    Each interval is the gap between consecutive distinct dates seen in stored snapshots. A
    re-measurement between two stored snapshots is not seen, so every interval is an upper
    bound on the provider's interval (amendment a)."""

    qubits: tuple[int, ...]
    resource: str
    """The adapter's stored measurement resource."""
    snapshots_with_values: NonNegativeInt
    """Snapshots read that hold a row of this resource and parameter."""
    distinct_dates: NonNegativeInt
    first_date: AwareDatetime | None
    last_date: AwareDatetime | None
    bound: Literal["upper"] = "upper"
    """Every interval of this series is an upper bound on the provider's interval."""
    interval_min: Metric | None
    interval_median: Metric | None
    interval_max: Metric | None
    not_enough_history: str | None
    """Set, with both counts, when the series has fewer than ``MINIMUM_DATES`` dates."""


class GroupHistory(DomainModel):
    """Stored intervals of a group's series. No ratio, expected date or threshold exists."""

    series_with_enough_history: NonNegativeInt
    series: list[IntervalSeries]
    bound: Literal["upper"] = "upper"
    """The range below is of upper bounds on the provider's interval."""
    median_interval_min: Metric | None
    """The smallest median interval over series with enough history."""
    median_interval_max: Metric | None
    """The largest median interval over series with enough history."""


class HistoryCoverage(DomainModel):
    """The stored snapshots read for the intervals, and their spacing."""

    provider: str
    backend_name: str
    snapshots_read: NonNegativeInt
    snapshots_without_calibrated_at: NonNegativeInt
    """Stored snapshots of the device with no ``calibrated_at``: they cannot be placed in the
    window and are not read."""
    earliest_calibrated_at: AwareDatetime | None
    latest_calibrated_at: AwareDatetime | None
    median_gap: Metric | None
    largest_gap: Metric | None
    history_snapshot_set: str
    """SHA-256 of the sorted IDs of the snapshots read."""
    minimum_dates: PositiveInt = MINIMUM_DATES


class AgeGroup(DomainModel):
    """One parameter of one resource kind (and operation) across the footprint."""

    resource_kind: ResourceKind
    operation: str | None
    parameter: str
    unit: str | None
    """The entries' unit when they all share one, otherwise None."""
    footprint_resources: NonNegativeInt
    """Footprint resources of this kind and operation that have calibration entries: the
    entries plus ``not_reported``."""
    with_age_at_capture: NonNegativeInt
    with_age_at_as_of: NonNegativeInt
    no_date: NonNegativeInt
    date_after_capture: NonNegativeInt
    date_after_as_of: NonNegativeInt
    not_reported: list[tuple[int, ...]] = Field(default_factory=list)
    """Footprint resources of this kind and operation that do not report the parameter."""
    entries: list[AgeEntry]
    oldest_at_capture: OldestAge | None
    oldest_at_as_of: OldestAge | None
    median_at_capture: Metric | None
    median_at_as_of: Metric | None
    history: GroupHistory | None = None
    """Stored intervals (M1.6c). None when no history was read."""


class OldestOverall(DomainModel):
    """A group holding the footprint's earliest dated value among values with an age at
    ``as_of``. Several groups are listed when they share that date."""

    resource_kind: ResourceKind
    operation: str | None
    parameter: str
    resources: list[tuple[int, ...]]
    measured_at: AwareDatetime
    age_at_capture: Metric | None
    age_at_as_of: Metric


class ExcludedEntry(DomainModel):
    """A footprint value, operation or provider block that gets no age, with the reason."""

    resource_kind: ExcludedKind
    operation: str | None
    qubits: tuple[int, ...]
    parameter: str | None
    """None when the whole operation, or provider data not scoped to resources
    (``resource_kind="unscoped"``), is excluded."""
    reason: str
    source: str


class UnavailableResource(DomainModel):
    """A footprint resource with no calibration entry in the snapshot."""

    resource_kind: ResourceKind
    operation: str | None
    qubits: tuple[int, ...]
    note: str | None


class FootprintAgeReport(DomainModel):
    """Ages of a footprint's calibration values in one snapshot. Never stored."""

    schema_version: Literal[1] = 1
    age_report_id: str
    """Hash of the method version, the snapshot ID, the footprint source and ``as_of``."""
    method_version: str
    status: AgeReportStatus
    reason: str | None
    as_of: AwareDatetime
    as_of_source: AsOfSource
    snapshot: AgeSnapshotSide
    footprint_source: FootprintRunSource | FootprintCompilationSource = Field(discriminator="kind")
    presence_checked: bool
    """Whether every footprint resource was looked up in the snapshot's configuration."""
    missing_resources: list[str] = Field(default_factory=list)
    """Footprint resources the snapshot's device does not have, each named."""
    footprint: PhysicalFootprint
    capture_to_as_of: Metric | None
    """``as_of`` minus the first live capture: the same for every value of the snapshot."""
    age_at_capture_unavailable_reason: str | None
    groups: list[AgeGroup] = Field(default_factory=list)
    oldest_overall: list[OldestOverall] = Field(default_factory=list)
    excluded: list[ExcludedEntry] = Field(default_factory=list)
    unavailable_resources: list[UnavailableResource] = Field(default_factory=list)
    history_window: HistoryWindow | None = None
    """The window of stored snapshots for intervals, always set by the service (amendment e)."""
    history_coverage: HistoryCoverage | None = None
    """None when the report has no parameter group, so no history is read."""
    notes: list[str] = Field(default_factory=list)
    limitations: list[str]
