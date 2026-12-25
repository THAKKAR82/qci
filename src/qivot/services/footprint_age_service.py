"""FootprintAgeService: calibration ages of a stored run's footprint in a stored snapshot.

Read-only: it never writes to either repository, and the report is never persisted.
"""

from collections.abc import Mapping
from datetime import UTC, datetime

from qivot.compare.age_history import history_resources, history_window, with_stored_intervals
from qivot.compare.ages import footprint_ages
from qivot.core.ports import FootprintAgeSupport, RunRepository, SnapshotRepository
from qivot.domain.ages import FootprintAgeReport


def utc_now() -> datetime:
    """The clock for a defaulted ``as_of``. Tests replace it."""
    return datetime.now(UTC)


def default_as_of() -> datetime:
    """The current UTC time, truncated to whole seconds (ADR 0011, section 1)."""
    return utc_now().astimezone(UTC).replace(microsecond=0)


class FootprintAgeService:
    def __init__(
        self,
        runs: RunRepository,
        snapshots: SnapshotRepository,
        supports: Mapping[str, FootprintAgeSupport],
    ) -> None:
        self._runs = runs
        self._snapshots = snapshots
        self._supports = dict(supports)

    def ages(
        self,
        snapshot_id: str,
        footprint_run_id: str,
        as_of: datetime | None = None,
        history_days: int | None = None,
    ) -> FootprintAgeReport:
        """``as_of`` None means now. ``history_days`` None reads all stored history up to
        ``as_of`` (ADR 0011, amendment e). Raises ``RunNotFoundError`` or
        ``SnapshotNotFoundError`` for an unknown ID, and ``ValueError`` for a
        ``history_days`` below 1."""
        if history_days is not None and history_days < 1:
            raise ValueError("history_days must be a positive whole number")
        snapshot = self._snapshots.get(snapshot_id)
        run = self._runs.get(footprint_run_id)
        captures = self._snapshots.captures(snapshot_id)
        when = default_as_of() if as_of is None else as_of.astimezone(UTC)
        report = footprint_ages(
            run, snapshot, captures, when, "now" if as_of is None else "given", self._supports.get
        )
        window = history_window(when, history_days)
        support = self._supports.get(snapshot.provider)
        if support is None or not report.groups:
            return with_stored_intervals(report, window, None, None)
        history = self._snapshots.measurement_history(
            snapshot.provider, snapshot.backend_name, history_resources(report.groups, support)
        )
        return with_stored_intervals(report, window, history, support)
