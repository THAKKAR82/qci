"""Errors shared across Qivot layers."""


class QivotError(Exception):
    """Base class for Qivot errors."""


class WorkloadLoadError(QivotError):
    """The workload could not be loaded into a circuit."""


class UnknownBackendError(QivotError):
    """The requested backend is not available from the provider adapter."""


class RunNotFoundError(QivotError):
    """No run with the given ID exists."""


class DuplicateRunError(QivotError):
    """A run with the given ID already exists. Runs are immutable."""


class SchemaVersionError(QivotError):
    """The store or record uses a schema version this Qivot cannot read."""


class InvalidObservableError(QivotError):
    """A requested observable does not fit the runs being compared."""


class SnapshotNotFoundError(QivotError):
    """No calibration snapshot with the given ID exists."""


class CaptureRejectedError(QivotError):
    """The backend cannot be captured as live calibration, e.g. a fake or a simulator."""


class FixtureExportError(QivotError):
    """A fixture could not be exported safely. Nothing was written."""


class ReadOnlyStoreError(QivotError):
    """A write was attempted through a repository opened read-only."""


class DamagedStoreError(QivotError):
    """A store has some of its tables but not all, or lacks its schema version row."""


class TooManyRequestsError(QivotError):
    """The provider answered a request with too-many-requests. Nothing is retried."""


class LookupRejectedError(QivotError):
    """A historical lookup returned a document without a date, or dated after the requested
    time. Nothing was stored for that request."""


class BackfillRejectedError(QivotError):
    """A backfill cannot be made as requested (fake, simulator, or beyond the verified depth).
    Nothing was requested."""


class PreflightCompilationError(QivotError):
    """A pre-flight compilation could not be done: the stored payloads could not be decoded,
    the target could not be built, or the transpiler raised (ADR 0011, section 7). Exit 1."""
