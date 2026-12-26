"""Calibration ages of a footprint in a stored snapshot: the footprint of a stored run
(``FootprintAgeService``), or of one offline pre-flight compilation of a workload
(``PreflightAgeService``, ADR 0011 section 7).

Read-only: they never write to a repository, and the report is never persisted.
"""

import secrets
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from qivot.compare.age_history import history_resources, history_window, with_stored_intervals
from qivot.compare.ages import footprint_ages, preflight_ages
from qivot.compare.footprint import extract_footprint
from qivot.core.errors import PreflightCompilationError
from qivot.core.hashing import sha256_hex
from qivot.core.ports import (
    FootprintAgeSupport,
    PreflightCompiler,
    PreflightOutput,
    RunRepository,
    SnapshotRepository,
)
from qivot.domain.ages import (
    PREFLIGHT_METHOD_VERSION,
    FootprintAgeReport,
    FootprintCompilationSource,
    PreflightTranspiled,
)
from qivot.domain.circuit import CompileConfig
from qivot.domain.snapshot import CalibrationSnapshot

NOT_COMPILED = "not compiled: the snapshot has no configuration to build a target from"


def utc_now() -> datetime:
    """The clock for a defaulted ``as_of``. Tests replace it."""
    return datetime.now(UTC)


def default_as_of() -> datetime:
    """The current UTC time, truncated to whole seconds (ADR 0011, section 1)."""
    return utc_now().astimezone(UTC).replace(microsecond=0)


def choose_seed() -> int:
    """A transpiler seed for a pre-flight compilation given none (amendment c). Tests
    replace it."""
    return secrets.randbelow(2**31)


def _with_history(
    report: FootprintAgeReport,
    snapshots: SnapshotRepository,
    snapshot: CalibrationSnapshot,
    support: FootprintAgeSupport | None,
    when: datetime,
    history_days: int | None,
) -> FootprintAgeReport:
    window = history_window(when, history_days)
    if support is None or not report.groups:
        return with_stored_intervals(report, window, None, None)
    history = snapshots.measurement_history(
        snapshot.provider, snapshot.backend_name, history_resources(report.groups, support)
    )
    return with_stored_intervals(report, window, history, support)


def _check_history_days(history_days: int | None) -> None:
    if history_days is not None and history_days < 1:
        raise ValueError("history_days must be a positive whole number")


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
        _check_history_days(history_days)
        snapshot = self._snapshots.get(snapshot_id)
        run = self._runs.get(footprint_run_id)
        captures = self._snapshots.captures(snapshot_id)
        when = default_as_of() if as_of is None else as_of.astimezone(UTC)
        report = footprint_ages(
            run, snapshot, captures, when, "now" if as_of is None else "given", self._supports.get
        )
        support = self._supports.get(snapshot.provider)
        return _with_history(report, self._snapshots, snapshot, support, when, history_days)


class PreflightAgeService:
    """Ages for the footprint of one offline compilation of a workload against a target built
    from the snapshot's own configuration and properties (ADR 0011, section 7). Nothing is
    executed and nothing is stored."""

    def __init__(
        self,
        snapshots: SnapshotRepository,
        supports: Mapping[str, FootprintAgeSupport],
        compilers: Mapping[str, PreflightCompiler],
    ) -> None:
        self._snapshots = snapshots
        self._supports = dict(supports)
        self._compilers = dict(compilers)

    def ages(
        self,
        snapshot_id: str,
        workload: Path,
        entrypoint: str = "build",
        optimization_level: int = 2,
        seed_transpiler: int | None = None,
        as_of: datetime | None = None,
        history_days: int | None = None,
    ) -> FootprintAgeReport:
        """Defaults as for ``qivot run`` (amendment c). Without ``seed_transpiler`` a seed is
        chosen, used and recorded. Raises ``SnapshotNotFoundError``, ``WorkloadLoadError``
        when the workload does not load, ``PreflightCompilationError`` when the compilation
        cannot be done, and ``ValueError`` for a ``history_days`` below 1."""
        _check_history_days(history_days)
        snapshot = self._snapshots.get(snapshot_id)
        captures = self._snapshots.captures(snapshot_id)
        compiler = self._compilers.get(snapshot.provider)
        if compiler is None:
            raise PreflightCompilationError(
                f"no pre-flight compilation for provider {snapshot.provider!r}"
            )
        when = default_as_of() if as_of is None else as_of.astimezone(UTC)
        given = seed_transpiler is not None
        config = CompileConfig(
            optimization_level=optimization_level,
            seed_transpiler=seed_transpiler if seed_transpiler is not None else choose_seed(),
        )
        loaded = compiler.loader.load(workload, entrypoint)
        support = self._supports.get(snapshot.provider)
        output: PreflightOutput | None = None
        if support is not None and support.resources.has_configuration(snapshot):
            output = compiler.compile(loaded, snapshot, config)
        source = FootprintCompilationSource(
            method_version=PREFLIGHT_METHOD_VERSION,
            provider=snapshot.provider,
            backend_name=snapshot.backend_name,
            workload=loaded.source,
            compile_config=config,
            seed_transpiler_source="given" if given else "chosen",
            packages=compiler.packages(),
            target=compiler.target,
            transpiled=None if output is None else _transpiled(output),
        )
        footprint = (
            extract_footprint(None, None, missing_reason=NOT_COMPILED)
            if output is None
            else extract_footprint(
                output.transpiled.qasm3,
                output.layout,
                missing_reason=f"OpenQASM 3 export failed: {output.transpiled.qasm3_error}",
            )
        )
        report = preflight_ages(
            source,
            footprint,
            snapshot,
            captures,
            when,
            "now" if as_of is None else "given",
            support,
        )
        return _with_history(report, self._snapshots, snapshot, support, when, history_days)


def _transpiled(output: PreflightOutput) -> PreflightTranspiled:
    summary = output.transpiled
    return PreflightTranspiled(
        compiler=output.compiler,
        qasm3_sha256=None if summary.qasm3 is None else sha256_hex(summary.qasm3.encode()),
        qasm3_error=summary.qasm3_error,
        depth=summary.depth,
        two_qubit_gate_count=summary.two_qubit_gate_count,
        op_counts=summary.op_counts,
    )
