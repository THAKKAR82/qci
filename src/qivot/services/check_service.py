"""``qivot check`` (M2a, ADR 0013): evaluate a validated check file against the stores.

Read-only: nothing is written and the report is never stored. The snapshot of each check is
chosen from the stored snapshot list and the captures of each listed snapshot, which read no
raw payload; only the chosen snapshot is loaded. Ages come from ``footprint_ages`` without
stored intervals, so measurement history is never read (amendment f). A check that could not
be evaluated never stops the others.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Literal

from qivot.compare.ages import footprint_ages
from qivot.compare.checks import (
    SnapshotChoice,
    check_report_id,
    check_snapshot,
    choose_snapshot,
    evaluate,
    result,
    snapshot_too_old,
    summarize,
)
from qivot.core.errors import RunNotFoundError
from qivot.core.ports import FootprintAgeSupport, RunRepository, SnapshotRepository
from qivot.domain.ages import FootprintAgeReport
from qivot.domain.checks import (
    CHECK_POLICY_VERSION,
    LIMITATIONS,
    CalibrationCheck,
    CheckFile,
    CheckFileRef,
    CheckOutcome,
    CheckReport,
    CheckResult,
)
from qivot.domain.run import Run
from qivot.domain.snapshot import CalibrationSnapshot, SnapshotCapture

CALIBRATION_LIMITATIONS = (1, 5, 7, 8)


class CheckService:
    def __init__(
        self,
        runs: RunRepository,
        snapshots: SnapshotRepository,
        supports: Mapping[str, FootprintAgeSupport],
    ) -> None:
        self._runs = runs
        self._snapshots = snapshots
        self._supports = dict(supports)
        self._run_cache: dict[str, Run | None] = {}
        self._choice_cache: dict[str, SnapshotChoice | str] = {}
        self._snapshot_cache: dict[str, tuple[CalibrationSnapshot, list[SnapshotCapture]]] = {}
        self._report_cache: dict[tuple[str, str], FootprintAgeReport] = {}

    def check(
        self,
        checks: CheckFile,
        path: str,
        file_sha256: str,
        as_of: datetime,
        as_of_source: Literal["given", "now"],
    ) -> CheckReport:
        results = [self._one(c, as_of, as_of_source) for c in checks.checks]
        return CheckReport(
            check_report_id=check_report_id(file_sha256, as_of, results),
            policy_version=CHECK_POLICY_VERSION,
            file=CheckFileRef(path=path, sha256=file_sha256, file_schema=checks.file_schema),
            as_of=as_of,
            as_of_source=as_of_source,
            summary=summarize(results),
            checks=results,
            limitations=[LIMITATIONS[n] for n in CALIBRATION_LIMITATIONS],
        )

    def _run(self, run_id: str) -> Run | None:
        if run_id not in self._run_cache:
            try:
                self._run_cache[run_id] = self._runs.get(run_id)
            except RunNotFoundError:
                self._run_cache[run_id] = None
        return self._run_cache[run_id]

    def _choice(self, device: str, as_of: datetime) -> SnapshotChoice | str:
        if device not in self._choice_cache:
            items = [i for i in self._snapshots.list_snapshots(device) if i.backend_name == device]
            captures: dict[str, Sequence[SnapshotCapture]] = {
                i.snapshot_id: self._snapshots.captures(i.snapshot_id) for i in items
            }
            self._choice_cache[device] = choose_snapshot(device, items, captures, as_of)
        return self._choice_cache[device]

    def _report(
        self, run: Run, snapshot_id: str, as_of: datetime, as_of_source: Literal["given", "now"]
    ) -> FootprintAgeReport:
        key = (run.run_id, snapshot_id)
        if key not in self._report_cache:
            if snapshot_id not in self._snapshot_cache:
                self._snapshot_cache[snapshot_id] = (
                    self._snapshots.get(snapshot_id),
                    self._snapshots.captures(snapshot_id),
                )
            snapshot, captures = self._snapshot_cache[snapshot_id]
            self._report_cache[key] = footprint_ages(
                run, snapshot, captures, as_of, as_of_source, self._supports.get
            )
        return self._report_cache[key]

    def _one(
        self, check: CalibrationCheck, as_of: datetime, as_of_source: Literal["given", "now"]
    ) -> CheckResult:
        reasons: list[str] = []
        run = self._run(check.footprint_run)
        if run is None:
            reasons.append(f"footprint run {check.footprint_run} is not in the store")
        choice = self._choice(check.device, as_of)
        snapshot = None
        if isinstance(choice, str):
            reasons.append(choice)
        else:
            snapshot = check_snapshot(choice, as_of, check.snapshot_max_age_hours)
            too_old = snapshot_too_old(snapshot, check.device)
            if too_old is not None:
                reasons.append(too_old)
        if reasons or run is None or snapshot is None:
            return result(check, CheckOutcome.NOT_EVALUATED, snapshot=snapshot, reasons=reasons)
        report = self._report(run, snapshot.snapshot_id, as_of, as_of_source)
        e = evaluate(check, report)
        return result(
            check,
            e.outcome,
            snapshot=snapshot,
            footprint=e.footprint,
            watched=e.watched,
            readings=e.readings,
            reasons=e.reasons,
            available=e.available,
            notes=e.notes,
        )
