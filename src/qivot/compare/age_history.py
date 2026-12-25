"""Stored re-measurement intervals for a footprint ages report (M1.6c, ADR 0011 section 3).

Context only from the user's own stored snapshots, never from a built-in cadence. A series is
the distinct provider dates of one footprint resource's parameter across the stored snapshots
of the device in the history window. Each interval between consecutive distinct dates is an
upper bound on the provider's interval, since a re-measurement between two stored snapshots
is not seen. No ratio of an age to an interval, expected next date or threshold is computed.

Provider-neutral: stored resource identifiers come from the adapter's
``MeasurementResourceIndex``, and are never built or parsed here.
"""

import statistics
from collections.abc import Sequence
from datetime import datetime, timedelta
from itertools import pairwise

from qivot.core.hashing import hash_json
from qivot.core.ports import FootprintAgeSupport, MeasurementHistory
from qivot.domain.ages import (
    MINIMUM_DATES,
    AgeGroup,
    FootprintAgeReport,
    GroupHistory,
    HistoryCoverage,
    HistoryWindow,
    IntervalSeries,
)
from qivot.domain.comparison import ResourceKind
from qivot.domain.metric import EvidenceKind, Metric

INTERVAL_SOURCE = "intervals between consecutive distinct measured_at dates in stored snapshots"


def history_window(as_of: datetime, days: int | None) -> HistoryWindow:
    """All stored history up to ``as_of``, or the ``days`` before it (amendment e)."""
    return HistoryWindow(
        days=days, start=None if days is None else as_of - timedelta(days=days), end=as_of
    )


def _seconds(name: str, method: str, value: float) -> Metric:
    return Metric(
        name=name,
        value=value,
        unit="s",
        kind=EvidenceKind.CALCULATED,
        method=method,
        method_version="1",
    )


def _label(group: AgeGroup, qubits: Sequence[int]) -> str:
    if group.resource_kind is ResourceKind.QUBIT:
        return f"qubit {qubits[0]} {group.parameter}"
    return f"{group.operation}({','.join(str(q) for q in qubits)}) {group.parameter}"


def _in_window(when: datetime | None, window: HistoryWindow) -> bool:
    if when is None or when > window.end:
        return False
    return window.start is None or when >= window.start


def history_resources(
    groups: Sequence[AgeGroup], support: FootprintAgeSupport
) -> list[tuple[str, str]]:
    """The stored ``(resource, parameter)`` pairs of every group entry."""
    index = support.measurement_resources
    return sorted(
        {(index.resource(g.operation, e.qubits), g.parameter) for g in groups for e in g.entries}
    )


def coverage(
    history: MeasurementHistory, window: HistoryWindow, provider: str, backend_name: str
) -> tuple[HistoryCoverage, set[str]]:
    """The snapshots read and their spacing, and the set of their IDs."""
    read = sorted(
        (s for s in history.snapshots if _in_window(s.calibrated_at, window)),
        key=lambda s: (s.calibrated_at, s.snapshot_id),
    )
    times = [s.calibrated_at for s in read if s.calibrated_at is not None]
    gaps = [(later - earlier).total_seconds() for earlier, later in pairwise(times)]
    ids = sorted(s.snapshot_id for s in read)
    return (
        HistoryCoverage(
            provider=provider,
            backend_name=backend_name,
            snapshots_read=len(read),
            snapshots_without_calibrated_at=sum(
                1 for s in history.snapshots if s.calibrated_at is None
            ),
            earliest_calibrated_at=times[0] if times else None,
            latest_calibrated_at=times[-1] if times else None,
            median_gap=_seconds(
                "stored_snapshot_median_gap",
                "statistics.median of gaps between consecutive calibrated_at of the snapshots read",
                float(statistics.median(gaps)),
            )
            if gaps
            else None,
            largest_gap=_seconds(
                "stored_snapshot_largest_gap",
                "maximum of gaps between consecutive calibrated_at of the snapshots read",
                max(gaps),
            )
            if gaps
            else None,
            history_snapshot_set=hash_json(ids),
        ),
        set(ids),
    )


def interval_series(
    group: AgeGroup,
    qubits: tuple[int, ...],
    resource: str,
    history: MeasurementHistory,
    read: set[str],
    window: HistoryWindow,
    backend_name: str,
) -> IntervalSeries:
    rows = [
        r
        for r in history.rows
        if r.snapshot_id in read and r.resource == resource and r.parameter == group.parameter
    ]
    dates = sorted(
        {r.measured_at for r in rows if r.measured_at is not None and r.measured_at <= window.end}
    )
    intervals = [(later - earlier).total_seconds() for earlier, later in pairwise(dates)]
    enough = len(dates) >= MINIMUM_DATES
    snapshots = len(read)
    return IntervalSeries(
        qubits=qubits,
        resource=resource,
        snapshots_with_values=len({r.snapshot_id for r in rows}),
        distinct_dates=len(dates),
        first_date=dates[0] if dates else None,
        last_date=dates[-1] if dates else None,
        interval_min=_seconds(
            "stored_interval_min", f"minimum of {INTERVAL_SOURCE}", min(intervals)
        )
        if enough
        else None,
        interval_median=_seconds(
            "stored_interval_median",
            f"statistics.median of {INTERVAL_SOURCE}",
            float(statistics.median(intervals)),
        )
        if enough
        else None,
        interval_max=_seconds(
            "stored_interval_max", f"maximum of {INTERVAL_SOURCE}", max(intervals)
        )
        if enough
        else None,
        not_enough_history=None
        if enough
        else (
            f"not enough stored history: {len(dates)} distinct measurement "
            f"{'date' if len(dates) == 1 else 'dates'} of {_label(group, qubits)} in "
            f"{snapshots} stored {'snapshot' if snapshots == 1 else 'snapshots'} of "
            f"{backend_name}; at least {MINIMUM_DATES} are needed."
        ),
    )


def group_history(
    group: AgeGroup,
    support: FootprintAgeSupport,
    history: MeasurementHistory,
    read: set[str],
    window: HistoryWindow,
    backend_name: str,
) -> GroupHistory:
    index = support.measurement_resources
    series = [
        interval_series(
            group,
            e.qubits,
            index.resource(group.operation, e.qubits),
            history,
            read,
            window,
            backend_name,
        )
        for e in group.entries
    ]
    medians = [s.interval_median.value for s in series if s.interval_median is not None]
    return GroupHistory(
        series_with_enough_history=len(medians),
        series=series,
        median_interval_min=_seconds(
            "stored_interval_median_min",
            "minimum over the group's series of stored_interval_median",
            min(medians),
        )
        if medians
        else None,
        median_interval_max=_seconds(
            "stored_interval_median_max",
            "maximum over the group's series of stored_interval_median",
            max(medians),
        )
        if medians
        else None,
    )


def with_stored_intervals(
    report: FootprintAgeReport,
    window: HistoryWindow,
    history: MeasurementHistory | None,
    support: FootprintAgeSupport | None,
) -> FootprintAgeReport:
    """``report`` with its history window, and, when it has groups, their stored intervals
    and the coverage of the store. ``age_report_id`` is unchanged: it does not cover the
    store's history (ADR 0011, section 6)."""
    if history is None or support is None or not report.groups:
        return report.model_copy(update={"history_window": window})
    device = report.snapshot.backend_name
    found, read = coverage(history, window, report.snapshot.provider, device)
    groups = [
        g.model_copy(update={"history": group_history(g, support, history, read, window, device)})
        for g in report.groups
    ]
    return report.model_copy(
        update={"history_window": window, "history_coverage": found, "groups": groups}
    )
