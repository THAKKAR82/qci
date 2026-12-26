"""Ports: the provider-neutral interfaces the services depend on.

Native SDK objects (circuits, backends) cross these interfaces only as opaque ``native``
handles. A handle must only be passed back to ports of the adapter that produced it.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from pydantic import JsonValue

from qivot.domain.ages import PreflightTarget
from qivot.domain.backend import Backend, BackendSnapshot, SnapshotSource
from qivot.domain.circuit import (
    CircuitSummary,
    CompilationRecord,
    CompileConfig,
    CompilerInfo,
    Layout,
)
from qivot.domain.comparison import FootprintCalibration
from qivot.domain.execution import ExecutionConfig, ExecutionResult
from qivot.domain.provenance import WorkloadSource
from qivot.domain.run import Run, RunListItem
from qivot.domain.snapshot import (
    CalibrationSnapshot,
    Measurement,
    SnapshotCapture,
    SnapshotListItem,
)


@dataclass(frozen=True)
class LoadedWorkload:
    source: WorkloadSource
    logical: CircuitSummary
    native: object


@dataclass(frozen=True)
class ResolvedBackend:
    backend: Backend
    native: object


@dataclass(frozen=True)
class CompiledCircuit:
    record: CompilationRecord
    native: object


@dataclass(frozen=True)
class ExecutionOutput:
    result: ExecutionResult
    primitive: str
    provider_job_id: str | None


class WorkloadLoader(Protocol):
    def load(self, path: Path, entrypoint: str) -> LoadedWorkload:
        """Load a workload. Raises ``WorkloadLoadError`` on failure."""
        ...


class BackendCatalog(Protocol):
    def resolve(self, name: str) -> ResolvedBackend:
        """Resolve a backend by name. Raises ``UnknownBackendError`` if unavailable."""
        ...

    def snapshot(self, backend: ResolvedBackend) -> BackendSnapshot:
        """Capture what is currently known about the backend, keeping raw payloads."""
        ...


class Compiler(Protocol):
    def compile(
        self, workload: LoadedWorkload, backend: ResolvedBackend, config: CompileConfig
    ) -> CompiledCircuit: ...


class Executor(Protocol):
    def execute(
        self, compiled: CompiledCircuit, backend: ResolvedBackend, config: ExecutionConfig
    ) -> ExecutionOutput: ...


class ProviderAdapter(Protocol):
    """All ports for one provider."""

    @property
    def provider_id(self) -> str: ...

    @property
    def relevant_packages(self) -> tuple[str, ...]:
        """Distribution names whose versions belong in environment provenance."""
        ...

    @property
    def loader(self) -> WorkloadLoader: ...

    @property
    def catalog(self) -> BackendCatalog: ...

    @property
    def compiler(self) -> Compiler: ...

    @property
    def executor(self) -> Executor: ...


class RunRepository(Protocol):
    """Insert-only run persistence. There is deliberately no update or delete."""

    def save(self, run: Run) -> None:
        """Insert a run. Raises ``DuplicateRunError`` if the ID exists."""
        ...

    def get(self, run_id: str) -> Run:
        """Return a run. Raises ``RunNotFoundError`` if absent."""
        ...

    def list_runs(self, limit: int | None = None) -> list[RunListItem]:
        """Newest first."""
        ...


class SnapshotResourceIndex(Protocol):
    """Reads one provider's stored snapshot configuration (ADR 0005, section 7)."""

    def backend_snapshot(self, snapshot: CalibrationSnapshot) -> BackendSnapshot:
        """A ``BackendSnapshot`` view of a stored snapshot, for a ``CalibrationReader``."""
        ...

    def missing_resources(
        self,
        snapshot: CalibrationSnapshot,
        qubits: Sequence[int],
        operations: Sequence[tuple[str, tuple[int, ...]]],
    ) -> list[str]:
        """Labels of the given physical resources the snapshot's device does not have.

        Presence is about the device, not about calibration: a present resource can still
        have unavailable calibration."""
        ...

    def has_configuration(self, snapshot: CalibrationSnapshot) -> bool:
        """Whether the snapshot holds a device configuration, so presence can be checked.
        Historical lookups have none (ADR 0008, section 3)."""
        ...


class CalibrationReader(Protocol):
    """Selects provider calibration for specific physical resources from a stored snapshot.

    Implementations interpret one provider's raw payload format. Missing data must be returned
    as unavailable (value None), never as zero.
    """

    def select(
        self,
        snapshot: BackendSnapshot,
        qubits: Sequence[int],
        operations: Sequence[tuple[str, tuple[int, ...]]],
    ) -> FootprintCalibration: ...


@dataclass(frozen=True)
class CapturedCalibration:
    """What a calibration source read, already redacted, with datetimes normalized to UTC."""

    provider: str
    backend_name: str
    backend_version: str | None
    source: SnapshotSource
    captured_at: datetime
    calibrated_at: datetime | None
    capture_options: dict[str, JsonValue]
    provider_raw: dict[str, JsonValue]
    redactions: list[str]
    measurements: list[Measurement]
    extraction_method: str
    extraction_method_version: str
    environment: dict[str, str]
    requested_before: datetime | None = None
    """Set for a historical lookup: the requested time, in UTC with a zero offset."""


@dataclass(frozen=True)
class SnapshotComparisonSupport:
    """What snapshot comparison needs from one provider's adapter."""

    reader: CalibrationReader
    resources: SnapshotResourceIndex
    error_parameters: tuple[str, ...]
    """The provider's error-type parameter names, as an explicit list. A parameter not listed
    is never reported as an error value."""


class FakeDeviceIndex(Protocol):
    """One provider's explicit fake-to-device correspondence (ADR 0007, section 2)."""

    def device_for(self, backend_name: str) -> str | None:
        """The real device whose calibration the named fake was built from, from an explicit
        list. None when the fake is not listed. A device name is never derived from a fake's
        name."""
        ...

    def recorded_device(self, snapshot: BackendSnapshot) -> tuple[str | None, str | None]:
        """The device name and version that a run's stored calibration payload records."""
        ...

    def missing_resources(
        self,
        snapshot: BackendSnapshot,
        qubits: Sequence[int],
        operations: Sequence[tuple[str, tuple[int, ...]]],
    ) -> list[str]:
        """Labels of the given physical resources a run's stored configuration does not
        have."""
        ...


@dataclass(frozen=True)
class RunSnapshotComparisonSupport:
    """What run-to-snapshot comparison needs from one provider's adapter."""

    snapshot: SnapshotComparisonSupport
    devices: FakeDeviceIndex
    mapping_source: str
    """Names the explicit list ``devices`` reads, for the output."""
    fake_package: str
    """The distribution whose installed fakes hold the frozen calibration. Its version is read
    from the run's environment provenance."""


class NonMeasurementIndex(Protocol):
    """One provider's explicit list of values that are not physical measurements (D24,
    ADR 0011 section 4). Core never names a provider parameter or operation."""

    @property
    def source(self) -> str:
        """Names the list, for the output."""
        ...

    def reason(self, operation: str | None, parameter: str) -> str | None:
        """Why this parameter of this operation (None for a qubit parameter) is not a
        physical measurement, or None when it is treated as one. Names are matched exactly."""
        ...


class MeasurementResourceIndex(Protocol):
    """Maps a footprint resource to one provider's stored measurement resource identifier
    (ADR 0011, section 3). Core never builds or parses these identifiers."""

    def resource(self, operation: str | None, qubits: Sequence[int]) -> str:
        """The ``resource`` of the stored measurement rows of this qubit (operation None) or
        of this operation on these ordered qubits."""
        ...


@dataclass(frozen=True)
class FootprintAgeSupport:
    """What a footprint ages report needs from one provider's adapter (ADR 0011)."""

    reader: CalibrationReader
    resources: SnapshotResourceIndex
    devices: FakeDeviceIndex
    mapping_source: str
    """Names the explicit fake-to-device list ``devices`` reads, for the output."""
    non_measurements: NonMeasurementIndex
    unread_operations: Mapping[str, str]
    """Operations whose calibration the reader does not read at all, with the reason (for
    example readout reported under the measured qubit). Each is reported as excluded."""
    reader_source: str
    """Names the reader, as the source of ``unread_operations`` and of the reader's own
    exclusions."""
    measurement_resources: MeasurementResourceIndex
    """Maps footprint resources to stored measurement resources, for the stored history."""


@dataclass(frozen=True)
class PreflightOutput:
    """One offline compilation of a workload against a target built from a stored snapshot."""

    transpiled: CircuitSummary
    layout: Layout | None
    compiler: CompilerInfo


class PreflightCompiler(Protocol):
    """One provider's pre-flight compilation (ADR 0011, section 7): it loads a workload and
    compiles it, offline, against a target built from a stored snapshot's configuration and
    properties. No network, no account, nothing executed or stored."""

    @property
    def loader(self) -> WorkloadLoader: ...

    @property
    def target(self) -> PreflightTarget:
        """How the target is built: the builder, its fixed options, and the provider stages
        that are not applied."""
        ...

    def packages(self) -> dict[str, str | None]:
        """Installed versions of the provider packages that build the target and compile."""
        ...

    def compile(
        self, workload: LoadedWorkload, snapshot: CalibrationSnapshot, config: CompileConfig
    ) -> PreflightOutput:
        """Raises ``PreflightCompilationError`` when the payloads cannot be decoded, the
        target cannot be built, or the transpiler raises."""
        ...


@dataclass(frozen=True)
class HistorySnapshot:
    """A stored snapshot of one device, without its payloads."""

    snapshot_id: str
    calibrated_at: datetime | None


@dataclass(frozen=True)
class HistoryRow:
    """One stored measurement row of a requested resource and parameter."""

    snapshot_id: str
    resource: str
    parameter: str
    measured_at: datetime | None


@dataclass(frozen=True)
class MeasurementHistory:
    """Every stored snapshot of one provider and backend, and the stored measurement rows of
    the requested resources and parameters in them. Raw payloads are never read."""

    snapshots: list[HistorySnapshot]
    rows: list[HistoryRow]


class CalibrationSource(Protocol):
    def capture(self, backend_name: str) -> CapturedCalibration:
        """Read published calibration once. Raises ``CaptureRejectedError`` for a fake or a
        simulator. Never retries or polls."""
        ...


class HistoricalLookup(Protocol):
    """One opened device, ready for historical lookups."""

    def lookup(self, requested_before: datetime) -> CapturedCalibration:
        """One request for the latest calibration published before ``requested_before`` (an
        aware UTC datetime). Never retries. Raises ``TooManyRequestsError`` at the first
        too-many-requests response."""
        ...


class HistoricalCalibrationSource(Protocol):
    """One provider's historical calibration lookups (ADR 0008)."""

    provider: str

    def verified_depth_days(self, backend_name: str) -> int | None:
        """The verified lookup depth of a device in days, from an explicit list. None when the
        device is not listed, and then it is never backfilled. Raises
        ``BackfillRejectedError`` for a name the provider reserves for fakes."""
        ...

    def open(self, backend_name: str) -> HistoricalLookup:
        """Build the client and resolve the device. Raises ``BackfillRejectedError`` for a
        fake or a simulator. Requests no calibration."""
        ...


class SnapshotRepository(Protocol):
    """Insert-only snapshot persistence. There is deliberately no update or delete."""

    def save(
        self,
        snapshot: CalibrationSnapshot,
        measurements: Sequence[Measurement],
        capture: SnapshotCapture,
    ) -> tuple[CalibrationSnapshot, bool]:
        """Record a capture. If a snapshot with the same content hash exists, only the capture
        row is inserted, pointing at it. Returns the stored snapshot and whether it is new."""
        ...

    def get(self, snapshot_id: str) -> CalibrationSnapshot:
        """Raises ``SnapshotNotFoundError`` if absent."""
        ...

    def get_by_hash(self, content_hash: str) -> CalibrationSnapshot | None: ...

    def list_snapshots(
        self, backend_name: str | None = None, limit: int | None = None
    ) -> list[SnapshotListItem]:
        """Newest first capture first."""
        ...

    def measurements(self, snapshot_id: str) -> list[Measurement]:
        """In extraction order."""
        ...

    def captures(self, snapshot_id: str) -> list[SnapshotCapture]:
        """Oldest first."""
        ...

    def lookup_times(self, provider: str, backend_name: str) -> set[datetime]:
        """The ``requested_before`` of every stored historical lookup capture of a backend."""
        ...

    def measurement_history(
        self, provider: str, backend_name: str, resources: Sequence[tuple[str, str]]
    ) -> MeasurementHistory:
        """Every stored snapshot of the backend (ID and ``calibrated_at``), and the stored
        measurement rows of the given ``(resource, parameter)`` pairs in them. Reads no raw
        payload, and adds no table, column or index."""
        ...
