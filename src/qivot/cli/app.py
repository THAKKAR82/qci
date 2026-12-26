"""Qivot command-line interface: run, runs, show, compare, and calibration snapshots."""

import sys
from collections.abc import Callable, Sequence
from contextlib import redirect_stderr
from dataclasses import dataclass
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError

from qivot.adapters.qiskit_ibm import live as ibm_live
from qivot.adapters.qiskit_ibm.extra import EXTRA_MESSAGE, missing_sdk_modules
from qivot.cli.interactive import InteractiveUI
from qivot.core.errors import (
    BackfillRejectedError,
    CaptureRejectedError,
    DamagedStoreError,
    FixtureExportError,
    InvalidObservableError,
    LookupRejectedError,
    PreflightCompilationError,
    QivotError,
    RunNotFoundError,
    SchemaVersionError,
    SnapshotNotFoundError,
    TooManyRequestsError,
    WorkloadLoadError,
)
from qivot.core.selectors import (
    Entry,
    Kind,
    SelectorAmbiguousError,
    SelectorNotFoundError,
    SelectorUsageError,
    resolve,
)
from qivot.domain.ages import FootprintAgeReport
from qivot.domain.backend import SnapshotSource
from qivot.domain.circuit import CircuitSummary, CompileConfig
from qivot.domain.comparison import Comparison, ObservableSpec
from qivot.domain.execution import ExecutionConfig
from qivot.domain.run import Run, RunStatus
from qivot.domain.snapshot import CalibrationSnapshot, SnapshotCapture, SnapshotListItem
from qivot.services.run_service import RunRequest, RunService, sanitize_error_message
from qivot.services.snapshot_service import SnapshotService
from qivot.storage.location import (
    DB_FILENAME,
    create_store_directory,
    legacy_note,
    legacy_stores,
    store_location,
)
from qivot.storage.snapshots import SqliteSnapshotRepository
from qivot.storage.sqlite import SqliteRunRepository

app = typer.Typer(
    help="Qivot: instrumented, immutable records of quantum workload runs.",
    no_args_is_help=True,
    add_completion=False,
)


@app.callback()
def _legacy_store_note() -> None:
    # Every command opens a store or reports on it (where, doctor), so the note about stores
    # from earlier versions (./.qci before R1, the R1b per-user qci directory) is printed once
    # per invocation, on stderr (ADR 0009, section 3; ADR 0010). It only checks that the
    # files exist.
    legacies = legacy_stores(Path.cwd())
    if legacies:
        typer.echo(legacy_note(legacies, store_location()), err=True)


def store_dir() -> Path:
    """``$QIVOT_HOME``, else ``$QCI_HOME``, if set and non-empty; otherwise the per-user store
    directory."""
    return store_location().directory


def _open[T](open_store: Callable[[], T]) -> T:
    """Open a repository, turning a damaged or unsupported store into an error and exit 1."""
    try:
        return open_store()
    except (DamagedStoreError, SchemaVersionError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc


def _store_db(*, read_only: bool) -> Path:
    directory = store_dir()
    if not read_only:
        create_store_directory(directory)
    return directory / DB_FILENAME


def _repository(*, read_only: bool = False) -> SqliteRunRepository:
    return _open(lambda: SqliteRunRepository(_store_db(read_only=read_only), read_only=read_only))


def _snapshot_repository(*, read_only: bool = False) -> SqliteSnapshotRepository:
    """``read_only`` for commands that only read: they never create or write the store."""
    return _open(
        lambda: SqliteSnapshotRepository(_store_db(read_only=read_only), read_only=read_only)
    )


def _hub_lacks_ibm_extra(ui: InteractiveUI, title: str) -> bool:
    """In the hub, before the first prompt of an action that needs the ``ibm`` extra: show
    the command's own message and return True when the extra is missing."""
    if not missing_sdk_modules():
        return False
    ui.show_output(title, f"error: {EXTRA_MESSAGE}\n")
    return True


def _require_ibm_extra() -> None:
    """Exit 2 without the provider SDKs, before any store is opened or workload loaded."""
    if missing_sdk_modules():
        typer.echo(f"error: {EXTRA_MESSAGE}", err=True)
        raise typer.Exit(code=2)


def _calibration_stamp(value: datetime | None) -> str | None:
    """A fixed-width UTC string, so stamps order as text in the same order as in time."""
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f") if value else None


def _run_entries(repository: SqliteRunRepository) -> list[Entry]:
    return [(item.run_id, item.backend_name, item.run_id) for item in repository.list_runs()]


def _snapshot_entries(repository: SqliteSnapshotRepository) -> list[Entry]:
    return [
        (item.snapshot_id, item.backend_name, _calibration_stamp(item.calibrated_at))
        for item in repository.list_snapshots()
    ]


def _select(selector: str, entries: list[Entry], kind: Kind, role: str) -> str:
    """Resolve a selector (ADR 0009, section 5). Prints ``role: selector -> ID`` on stderr
    when the argument was not the ID itself; stdout is never touched."""
    try:
        chosen = resolve(selector, entries, kind)
    except SelectorUsageError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    except (SelectorNotFoundError, SelectorAmbiguousError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    if chosen != selector:
        typer.echo(f"{role}: {selector} -> {chosen}", err=True)
    return chosen


def _select_run(repository: SqliteRunRepository, selector: str, role: str) -> str:
    return _select(selector, _run_entries(repository), "run", role)


def _select_snapshot(repository: SqliteSnapshotRepository, selector: str, role: str) -> str:
    return _select(selector, _snapshot_entries(repository), "snapshot", role)


VerboseOption = Annotated[
    bool,
    typer.Option(
        "--verbose",
        help="Print the summary, then the full comparison text. No effect with --json.",
    ),
]


def _comparison_text(summary: str, full: Callable[[], str], verbose: bool) -> str:
    """The summary, or with --verbose the summary, a blank line and the full text."""
    return f"{summary}\n\n{full()}" if verbose else summary


RUN_SELECTOR = (
    "a run ID, a unique ID prefix of 8 or more characters, or [BACKEND:]latest[~N] "
    "(latest is the newest run, latest~1 the one before)"
)
SNAPSHOT_SELECTOR = (
    "a snapshot ID, a unique ID prefix of 8 or more characters, or BACKEND:latest[~N] "
    "(by calibrated_at: the newest calibration, then the one before)"
)


snapshot_app = typer.Typer(
    help="Read-only calibration snapshots of live hardware, captured now or looked up for "
    "past times. Nothing is executed.",
    no_args_is_help=True,
)
app.add_typer(snapshot_app, name="snapshot")


def _parse_observables(values: list[str]) -> list[ObservableSpec]:
    """Parse ``NAME=BITS[,BITS...]``. Bitstrings are provider counts keys, verbatim."""
    specs: list[ObservableSpec] = []
    for item in values:
        name, sep, bits = item.partition("=")
        if not sep or not name or not bits:
            raise typer.BadParameter(
                f"observable {item!r} must look like NAME=BITS[,BITS...]", param_hint="--observable"
            )
        try:
            specs.append(ObservableSpec(name=name, bitstrings=bits.split(",")))
        except ValidationError as exc:
            messages = "; ".join(e["msg"] for e in exc.errors())
            raise typer.BadParameter(
                f"observable {item!r}: {messages}", param_hint="--observable"
            ) from exc
    return specs


def _parse_tags(values: list[str]) -> dict[str, str]:
    tags: dict[str, str] = {}
    for item in values:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise typer.BadParameter(f"tag {item!r} must look like key=value", param_hint="--tag")
        tags[key] = value
    return tags


@dataclass(frozen=True)
class EffectiveSeeds:
    transpiler: int | None
    simulator: int | None


def resolve_seeds(
    seed: int | None, seed_transpiler: int | None, seed_simulator: int | None
) -> EffectiveSeeds:
    """Resolve per-stage seeds: the specific flag wins, then ``--seed``, then None (unseeded)."""
    return EffectiveSeeds(
        transpiler=seed_transpiler if seed_transpiler is not None else seed,
        simulator=seed_simulator if seed_simulator is not None else seed,
    )


@app.command()
def run(
    workload: Annotated[Path, typer.Argument(help="Python file defining the workload.")],
    backend: Annotated[str, typer.Option(help="Backend name, e.g. fake_fez.")],
    seed: Annotated[
        int | None,
        typer.Option(
            help="Shorthand seed for both transpiler and simulator. A specific "
            "--seed-transpiler or --seed-simulator overrides it for that stage."
        ),
    ] = None,
    seed_transpiler: Annotated[
        int | None,
        typer.Option(help="Transpiler seed. Overrides --seed for compilation only."),
    ] = None,
    seed_simulator: Annotated[
        int | None,
        typer.Option(help="Simulator (sampling) seed. Overrides --seed for execution only."),
    ] = None,
    shots: Annotated[int, typer.Option(min=1, help="Number of shots.")] = 1000,
    optimization_level: Annotated[
        int, typer.Option(min=0, max=3, help="Transpiler optimization level.")
    ] = 2,
    entrypoint: Annotated[str, typer.Option(help="Function returning the circuit.")] = "build",
    tag: Annotated[list[str] | None, typer.Option(help="Tag as key=value; repeatable.")] = None,
) -> None:
    """Execute a workload, capture an immutable Run, persist it and print its ID.

    Seed precedence, per stage: the specific flag, then --seed, then unseeded. An unseeded
    stage lets Qiskit choose its own randomness, so its output may differ between runs.
    """
    _require_ibm_extra()
    # Imported here so that `qivot runs` / `qivot show` do not pay Qiskit's import cost.
    from qivot.adapters.qiskit_ibm import QiskitIbmAdapter

    seeds = resolve_seeds(seed, seed_transpiler, seed_simulator)
    request = RunRequest(
        workload_path=workload,
        backend_name=backend,
        entrypoint=entrypoint,
        compile_config=CompileConfig(
            optimization_level=optimization_level, seed_transpiler=seeds.transpiler
        ),
        execution_config=ExecutionConfig(shots=shots, seed_simulator=seeds.simulator),
        tags=_parse_tags(tag or []),
    )
    # Opening checks the store first: a damaged or other-version store exits 1 here, before
    # the workload is loaded and before any run record, succeeded or failed, exists.
    repository = _repository()
    try:
        result = RunService(QiskitIbmAdapter(), repository).run(request)
    except WorkloadLoadError as exc:
        typer.echo(f"error: {exc}", err=True)
        typer.echo("No run was recorded because the workload could not be loaded.", err=True)
        raise typer.Exit(code=2) from exc
    finally:
        repository.close()

    typer.echo(result.run_id)
    if result.status is RunStatus.FAILED and result.error is not None:
        typer.echo(
            f"run failed at stage '{result.error.stage}': "
            f"{result.error.error_type}: {result.error.message}",
            err=True,
        )
        typer.echo(
            f"The failed run was recorded. Inspect it with: qivot show {result.run_id}", err=True
        )
        raise typer.Exit(code=1)
    typer.echo(f"Run succeeded. Inspect it with: qivot show {result.run_id}", err=True)


@app.command()
def runs(
    limit: Annotated[int, typer.Option(min=1, help="Maximum number of runs to list.")] = 20,
) -> None:
    """List persisted runs, newest first."""
    repository = _repository(read_only=True)
    try:
        items = repository.list_runs(limit=limit)
    finally:
        repository.close()
    if not items:
        typer.echo("No runs recorded yet.")
        return
    header = f"{'RUN ID':<26}  {'CREATED (UTC)':<19}  {'STATUS':<9}  {'WORKLOAD':<16}  "
    header += f"{'BACKEND':<18}  COMMIT"
    typer.echo(header)
    for item in items:
        typer.echo(
            f"{item.run_id:<26}  {item.created_at.strftime('%Y-%m-%d %H:%M:%S'):<19}  "
            f"{item.status.value:<9}  {item.workload_name[:16]:<16}  "
            f"{(item.backend_name or '-')[:18]:<18}  {(item.git_commit or '-')[:10]}"
        )


@app.command()
def browse() -> None:
    """Open the keyboard-driven command hub."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        typer.echo(
            "The Qivot command hub needs an interactive terminal. Use `qivot --help` to see "
            "the direct commands."
        )
        raise typer.Exit(code=1)

    interactive_hub()


def _circuit_lines(label: str, summary: CircuitSummary) -> list[str]:
    ops = ", ".join(f"{name}={count}" for name, count in summary.op_counts.items())
    lines = [
        f"{label}:",
        f"  qubits={summary.num_qubits} clbits={summary.num_clbits} depth={summary.depth} "
        f"size={summary.size} two_qubit_gates={summary.two_qubit_gate_count}",
        f"  ops: {ops}",
        f"  two-qubit edges: {summary.two_qubit_edges}",
        f"  qasm3: {'captured' if summary.qasm3 else 'unavailable: ' + str(summary.qasm3_error)}"
        f" ({summary.exporter.name} {summary.exporter.version})",
    ]
    return lines


def render_run(r: Run) -> str:
    git = r.provenance.git
    env = r.provenance.environment
    lines = [
        f"Run {r.run_id}",
        f"  status:     {r.status.value}",
        f"  created:    {r.created_at.isoformat()}",
        f"  schema:     v{r.schema_version} (version {r.qci_version})",
    ]
    if r.tags:
        lines.append(f"  tags:       {r.tags}")
    if r.error:
        lines += [
            "Error:",
            f"  stage: {r.error.stage.value}",
            f"  type:  {r.error.error_type}",
            f"  message: {r.error.message}",
        ]
    lines += [
        "Workload:",
        f"  name: {r.workload.name}  entrypoint: {r.workload.entrypoint}",
        f"  source: {r.workload.source_path}",
        f"  source sha256: {r.workload.source_sha256}",
        "Provenance:",
        f"  git: commit={git.commit or '-'} branch={git.branch or '-'} "
        f"dirty={'-' if git.dirty is None else git.dirty} remote={git.remote or '-'}",
        f"  python: {env.python_implementation} {env.python_version} on {env.platform}",
        "  packages: " + ", ".join(f"{k}={v or 'not installed'}" for k, v in env.packages.items()),
        f"  environment hash: {env.config_hash}",
    ]
    lines += _circuit_lines("Logical circuit", r.logical_circuit)
    if r.backend:
        b = r.backend
        lines += [
            "Backend:",
            f"  {b.provider}/{b.name} version={b.version or '-'} qubits={b.num_qubits} "
            f"simulator={b.is_simulator}",
        ]
    if r.backend_snapshot:
        s = r.backend_snapshot
        raw = ", ".join(k for k, v in s.provider_raw.items() if v is not None) or "none"
        lines += [
            "Backend snapshot:",
            f"  source: {s.source.value}"
            + (
                "  (frozen fake calibration data, NOT live hardware)"
                if s.source == "static_fake"
                else ""
            ),
            f"  calibrated at: {s.calibrated_at.isoformat() if s.calibrated_at else 'unknown'}",
            f"  captured at:   {s.captured_at.isoformat()}",
            f"  basis gates: {', '.join(s.basis_gates)}",
            f"  coupling edges: {len(s.coupling_edges)}",
            f"  raw provider payloads: {raw}",
        ]
    if r.compilation:
        c = r.compilation
        lines += [
            "Compilation:",
            f"  compiler: {c.compiler.name} {c.compiler.version}",
            f"  config: optimization_level={c.config.optimization_level} "
            f"seed_transpiler={c.config.seed_transpiler}",
            f"  config hash: {c.config_hash}",
            f"  layout: initial={c.layout.initial if c.layout else '-'} "
            f"final={c.layout.final if c.layout else '-'}",
            f"  duration: {c.duration_ms:.1f} ms",
        ]
        lines += _circuit_lines("Transpiled circuit", c.output)
    if r.execution:
        e = r.execution
        lines += [
            "Execution:",
            f"  primitive: {e.primitive}",
            f"  config: shots={e.config.shots} seed_simulator={e.config.seed_simulator}",
            f"  config hash: {e.config_hash}",
            f"  started: {e.started_at.isoformat()}  finished: {e.finished_at.isoformat()}",
            f"  provider job id: {e.provider_job_id or '-'}",
        ]
    if r.result:
        lines.append(f"Result (measured, total_shots={r.result.total_shots}):")
        for register, counts in r.result.counts.items():
            ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
            lines.append(f"  {register}: " + ", ".join(f"{k}={v}" for k, v in ordered))
    if r.metrics:
        lines.append("Metrics:")
        for m in r.metrics:
            unit = f" {m.unit}" if m.unit else ""
            lines.append(
                f"  {m.name} = {m.value}{unit}  [{m.kind.value}; {m.method} v{m.method_version}]"
            )
    return "\n".join(lines)


@app.command()
def compare(
    baseline: Annotated[
        str | None, typer.Argument(help=f"Baseline run (the reference): {RUN_SELECTOR}.")
    ] = None,
    candidate: Annotated[
        str | None,
        typer.Argument(help="Candidate run (compared against baseline), selected the same way."),
    ] = None,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print the full comparison as JSON.")
    ] = False,
    observable: Annotated[
        list[str] | None,
        typer.Option(
            "--observable",
            help="NAME=BITS[,BITS...]: probability of the bitstring set, with Wilson and "
            "Newcombe intervals. Bitstrings are provider counts keys verbatim (Qiskit: "
            "classical bit 0 is the rightmost character). Repeatable.",
        ),
    ] = None,
    verbose: VerboseOption = False,
) -> None:
    """Report what changed from BASELINE to CANDIDATE. Deltas are candidate minus baseline.

    In a terminal, omit both selectors to choose saved runs interactively.

    Makes no better/worse, regression or causal claims.
    """
    if (
        baseline is None
        and candidate is None
        and not as_json
        and not observable
        and not verbose
        and sys.stdin.isatty()
        and sys.stdout.isatty()
    ):
        interactive_hub(start_action="Compare runs")
        return
    if baseline is None or candidate is None:
        raise typer.BadParameter("provide both baseline and candidate run selectors")

    from qivot.cli.render_compare import render_comparison
    from qivot.cli.render_summary import render_comparison_summary

    result = _comparison_result(baseline, candidate, _parse_observables(observable or []))
    typer.echo(
        result.model_dump_json(indent=2)
        if as_json
        else _comparison_text(
            render_comparison_summary(result), lambda: render_comparison(result), verbose
        )
    )


def _comparison_result(baseline: str, candidate: str, specs: list[ObservableSpec]) -> Comparison:
    # Qiskit-free: the calibration reader parses stored JSON only.
    from qivot.adapters.qiskit_ibm.adapter_ids import PROVIDER_ID
    from qivot.adapters.qiskit_ibm.calibration import IbmPropertiesCalibrationReader
    from qivot.services.compare_service import CompareService

    repository = _repository(read_only=True)
    try:
        baseline = _select_run(repository, baseline, "baseline")
        candidate = _select_run(repository, candidate, "candidate")
        result = CompareService(
            repository, {PROVIDER_ID: IbmPropertiesCalibrationReader()}
        ).compare(baseline, candidate, specs)
    except RunNotFoundError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except InvalidObservableError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    finally:
        repository.close()
    return result


@app.command()
def show(
    run_id: Annotated[str, typer.Argument(help=f"The run: {RUN_SELECTOR}.")],
    as_json: Annotated[bool, typer.Option("--json", help="Print the full record as JSON.")] = False,
) -> None:
    """Display a persisted run."""
    repository = _repository(read_only=True)
    try:
        record = repository.get(_select_run(repository, run_id, "run"))
    except RunNotFoundError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        repository.close()
    typer.echo(record.model_dump_json(indent=2) if as_json else render_run(record))


AccountOption = Annotated[
    str,
    typer.Option(
        help="Name of an account saved with QiskitRuntimeService.save_account. Qivot uses only "
        "saved accounts, never environment variables, and never stores or prints credentials."
    ),
]


def _safe_error(exc: BaseException, account: str) -> str:
    """Sanitized error text with the account name removed."""
    message = sanitize_error_message(str(exc))
    return message.replace(account, "[account]") if account else message


@snapshot_app.command("capture")
def snapshot_capture(
    backend: Annotated[str, typer.Option(help="Live IBM backend name, e.g. ibm_fez.")],
    account: AccountOption = ibm_live.DEFAULT_ACCOUNT,
) -> None:
    """Read the backend's published calibration once and store it as a snapshot.

    Uses the network. Runs once: no retries, polling or scheduling. Content identical to an
    existing snapshot adds only a capture record. On any error nothing is stored.
    """
    _require_ibm_extra()
    # Check the store before the network read: a damaged or other-version store exits 1
    # with no client built. Read-only, so an absent store is not created here.
    _snapshot_repository(read_only=True).close()
    source = ibm_live.IbmLiveCalibrationSource(account=account)
    try:
        captured = source.capture(backend)
    except CaptureRejectedError as exc:
        typer.echo(f"error: {_safe_error(exc, account)}", err=True)
        raise typer.Exit(code=2) from exc
    except Exception as exc:
        typer.echo(
            f"error: capture failed: {type(exc).__name__}: {_safe_error(exc, account)}", err=True
        )
        typer.echo("Nothing was recorded.", err=True)
        raise typer.Exit(code=1) from exc

    repository = _snapshot_repository()
    try:
        outcome = SnapshotService(repository).record(captured)
    finally:
        repository.close()
    snap = outcome.snapshot
    typer.echo(snap.snapshot_id)
    typer.echo(
        "New snapshot."
        if outcome.created
        else "Content identical to this existing snapshot; recorded one more capture.",
        err=True,
    )
    calibrated = snap.calibrated_at.isoformat() if snap.calibrated_at else "unknown"
    typer.echo(f"calibrated at: {calibrated}", err=True)
    typer.echo(f"measurements: {outcome.measurement_count}", err=True)
    if snap.provider_raw.get("properties") is None:
        typer.echo("note: the provider returned no properties payload.", err=True)
    typer.echo(f"Inspect it with: qivot snapshot show {snap.snapshot_id}", err=True)


BACKFILL_STAMP_NOTE = (
    "Backfilled history is documents by provider stamp time, not what a user would have seen "
    "at a given time: a document stamped before a requested time can have been published after "
    "it."
)


BACKFILL_HELP = "\n\n".join(
    [
        "Look up past calibration of a live device and store each returned document as a "
        "historical_lookup snapshot.",
        "Uses the network. One properties request per pending grid time: one UTC midnight per "
        "day (or every --step-hours hours), newest first, going back --days days, capped at the "
        "device's verified lookup depth (365 days for ibm_fez, ibm_kingston and "
        "ibm_marrakesh). Requested times are sent as UTC with a zero offset. A lookup stores "
        "no configuration: the provider keeps no configuration history.",
        BACKFILL_STAMP_NOTE,
        "Each invocation is bounded: at most --max-requests requests (default 30, at most "
        "100), with --pause seconds before each one (default 10, minimum 2). Qivot retries "
        "nothing and stops at the first error, including the first too-many-requests response "
        "(HTTP 429 or IBM error code 1202). The IBM client's own HTTP session may still retry "
        "some 5xx responses (up to 5 times, with backoff); that is outside Qivot's control. "
        "Every lookup stored before an error is kept. Grid times already stored are skipped "
        "without a request, so re-running the same command continues where the last one "
        "stopped.",
        "A returned document without a date, or dated after its requested time, stores "
        "nothing and stops with exit 1. Backfilled data stays in the local store: qivot snapshot "
        "export refuses it.",
    ]
)


@snapshot_app.command("backfill", help=BACKFILL_HELP)
def snapshot_backfill(
    backend: Annotated[str, typer.Option(help="Live IBM device name, e.g. ibm_fez.")],
    days: Annotated[
        int, typer.Option(min=1, help="How many days back, at most the verified depth.")
    ],
    step_hours: Annotated[
        int, typer.Option(min=1, help="Hours between grid times (24: UTC midnights).")
    ] = 24,
    max_requests: Annotated[
        int, typer.Option(min=1, max=100, help="Most requests in this invocation.")
    ] = 30,
    pause: Annotated[
        float, typer.Option(min=2.0, help="Seconds to wait before each request.")
    ] = 10.0,
    account: AccountOption = ibm_live.DEFAULT_ACCOUNT,
) -> None:
    _require_ibm_extra()
    from qivot.adapters.qiskit_ibm.historical import IbmHistoricalCalibrationSource
    from qivot.services.backfill_service import BackfillService, LookupResult

    service = BackfillService(IbmHistoricalCalibrationSource(account=account))
    # Check the store and plan before any request. Read-only, so nothing is created or
    # upcast when nothing is requested.
    reader = _snapshot_repository(read_only=True)
    try:
        plan = service.plan(reader, backend, days, step_hours)
    except BackfillRejectedError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    finally:
        reader.close()
    typer.echo(
        f"grid times: {len(plan.grid)}; already stored: {plan.already_stored}; "
        f"pending: {len(plan.pending)}",
        err=True,
    )
    if not plan.pending:
        typer.echo("Nothing to request.", err=True)
        return

    try:
        lookup = service.open(plan)
    except BackfillRejectedError as exc:
        typer.echo(f"error: {_safe_error(exc, account)}", err=True)
        raise typer.Exit(code=2) from exc
    except Exception as exc:
        typer.echo(
            f"error: backfill failed: {type(exc).__name__}: {_safe_error(exc, account)}",
            err=True,
        )
        typer.echo("Nothing was recorded.", err=True)
        raise typer.Exit(code=1) from exc

    stored: list[LookupResult] = []

    def show(result: LookupResult) -> None:
        stored.append(result)
        snap = result.outcome.snapshot
        calibrated = snap.calibrated_at.isoformat() if snap.calibrated_at else "unknown"
        typer.echo(
            f"{result.requested_before.isoformat()}  {snap.snapshot_id}  "
            f"calibrated_at={calibrated}  {'new' if result.outcome.created else 'existing'}"
        )

    repository = _snapshot_repository()
    try:
        report = service.run(
            repository,
            lookup,
            plan,
            max_requests=max_requests,
            pause_seconds=pause,
            on_result=show,
        )
    except TooManyRequestsError as exc:
        typer.echo(f"error: stopped: {exc}. Nothing was retried.", err=True)
        typer.echo(f"Lookups stored before it are kept: {len(stored)}.", err=True)
        raise typer.Exit(code=1) from exc
    except LookupRejectedError as exc:
        typer.echo(f"error: {exc}", err=True)
        typer.echo(f"Lookups stored before it are kept: {len(stored)}.", err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:
        typer.echo(
            f"error: backfill failed: {type(exc).__name__}: {_safe_error(exc, account)}",
            err=True,
        )
        typer.echo(f"Lookups stored before it are kept: {len(stored)}.", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        repository.close()
    typer.echo(f"requested: {report.requested}; remaining: {report.remaining}", err=True)
    if report.remaining:
        typer.echo("Re-run the same command to continue.", err=True)
    typer.echo(f"note: {BACKFILL_STAMP_NOTE}", err=True)


@app.command()
def snapshots(
    backend: Annotated[str | None, typer.Option(help="Only this backend.")] = None,
    limit: Annotated[int, typer.Option(min=1, help="Maximum number of snapshots.")] = 20,
) -> None:
    """List calibration snapshots, newest first capture first."""
    repository = _snapshot_repository(read_only=True)
    try:
        items = repository.list_snapshots(backend_name=backend, limit=limit)
    finally:
        repository.close()
    if not items:
        typer.echo("No snapshots recorded yet.")
        return
    typer.echo(
        f"{'SNAPSHOT ID':<26}  {'BACKEND':<18}  {'CALIBRATED (UTC)':<19}  "
        f"{'FIRST CAPTURE (UTC)':<19}  {'LAST CAPTURE (UTC)':<19}  CAPTURES"
    )
    fmt = "%Y-%m-%d %H:%M:%S"
    for item in items:
        calibrated = item.calibrated_at.strftime(fmt) if item.calibrated_at else "-"
        typer.echo(
            f"{item.snapshot_id:<26}  {item.backend_name[:18]:<18}  {calibrated:<19}  "
            f"{item.first_captured_at.strftime(fmt):<19}  "
            f"{item.last_captured_at.strftime(fmt):<19}  {item.capture_count}"
        )


def render_snapshot(
    snap: CalibrationSnapshot, captures: list[SnapshotCapture], measurement_count: int
) -> str:
    raw = ", ".join(k for k, v in snap.provider_raw.items() if v is not None) or "none"
    lines = [
        f"Snapshot {snap.snapshot_id}",
        f"  backend:        {snap.provider}/{snap.backend_name} "
        f"version={snap.backend_version or '-'}",
        f"  source:         {snap.source.value}",
        f"  calibrated at:  {snap.calibrated_at.isoformat() if snap.calibrated_at else 'unknown'}",
        f"  first captured: {snap.captured_at.isoformat()}",
        f"  captures:       {len(captures)}"
        + (f" (last {captures[-1].captured_at.isoformat()})" if captures else ""),
        f"  content hash:   {snap.content_hash}",
        f"  capture options: {snap.capture_options}",
        f"  measurements:   {measurement_count} "
        f"[{snap.extraction_method} v{snap.extraction_method_version}]",
        f"  redacted paths: {len(snap.redactions)}",
        "  environment:    " + ", ".join(f"{k}={v}" for k, v in snap.environment.items()),
        f"  raw provider payloads: {raw}",
    ]
    lookups = [c for c in captures if c.requested_before is not None]
    if lookups:
        lines.append(f"  historical lookups: {len(lookups)}")
        lines += [
            f"    {c.capture_id}  requested_before={c.requested_before.isoformat()}  "
            f"requested_at={c.captured_at.isoformat()}"
            for c in lookups
            if c.requested_before is not None
        ]
    return "\n".join(lines)


@snapshot_app.command("show")
def snapshot_show(
    snapshot_id: Annotated[str, typer.Argument(help=f"The snapshot: {SNAPSHOT_SELECTOR}.")],
    as_json: Annotated[bool, typer.Option("--json", help="Print the full record as JSON.")] = False,
) -> None:
    """Display a stored calibration snapshot."""
    repository = _snapshot_repository(read_only=True)
    try:
        snapshot_id = _select_snapshot(repository, snapshot_id, "snapshot")
        snap = repository.get(snapshot_id)
        captures = repository.captures(snapshot_id)
        measurement_count = len(repository.measurements(snapshot_id))
    except SnapshotNotFoundError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        repository.close()
    typer.echo(
        snap.model_dump_json(indent=2)
        if as_json
        else render_snapshot(snap, captures, measurement_count)
    )


@snapshot_app.command("export")
def snapshot_export(
    snapshot_id: Annotated[str, typer.Argument(help=f"The snapshot: {SNAPSHOT_SELECTOR}.")],
    fixture: Annotated[Path, typer.Option(help="Path of the fixture JSON file to write.")],
    account: AccountOption = ibm_live.DEFAULT_ACCOUNT,
) -> None:
    """Write a sanitized test fixture. Offline (developer use).

    Redacts again, replaces local IDs with placeholders, and aborts without writing if the
    output contains the saved account's token, instance or URL verbatim.
    """
    _require_ibm_extra()
    from qivot.adapters.qiskit_ibm.redact import redact_payload

    try:
        secrets = ibm_live.load_account_secrets(account)
    except Exception as exc:
        typer.echo(
            f"error: cannot read the saved account for the export scan ({type(exc).__name__}). "
            "Nothing was written.",
            err=True,
        )
        raise typer.Exit(code=1) from exc
    repository = _snapshot_repository(read_only=True)
    try:
        snapshot_id = _select_snapshot(repository, snapshot_id, "snapshot")
        text = SnapshotService(repository).export_fixture(
            snapshot_id, redact=redact_payload, secrets=secrets
        )
    except (SnapshotNotFoundError, FixtureExportError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        repository.close()
    fixture.parent.mkdir(parents=True, exist_ok=True)
    fixture.write_text(text, encoding="utf-8")
    typer.echo(f"wrote {fixture}", err=True)


@snapshot_app.command("compare")
def snapshot_compare(
    baseline: Annotated[
        str, typer.Argument(help=f"Baseline snapshot (the reference): {SNAPSHOT_SELECTOR}.")
    ],
    candidate: Annotated[str, typer.Argument(help="Candidate snapshot, selected the same way.")],
    footprint_run: Annotated[
        str,
        typer.Option(
            help="Run whose physical footprint selects the resources to compare. The run is "
            f"not compared with either snapshot. {RUN_SELECTOR[0].upper()}{RUN_SELECTOR[1:]}."
        ),
    ],
    allow_footprint_backend_mismatch: Annotated[
        bool,
        typer.Option(
            "--allow-footprint-backend-mismatch",
            help="Use a footprint run from another backend, such as fake_fez for ibm_fez "
            "snapshots. Every footprint resource must then exist in both snapshots.",
        ),
    ] = False,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print the full comparison as JSON.")
    ] = False,
    verbose: VerboseOption = False,
) -> None:
    """Report what differs from BASELINE to CANDIDATE snapshot, for one run's footprint.

    Offline and read-only; nothing is stored. Deltas are candidate minus baseline.
    """
    from qivot.adapters.qiskit_ibm.adapter_ids import PROVIDER_ID
    from qivot.adapters.qiskit_ibm.calibration import snapshot_comparison_support
    from qivot.cli.render_snapshot_compare import render_snapshot_comparison
    from qivot.cli.render_summary import render_snapshot_comparison_summary
    from qivot.services.snapshot_compare_service import SnapshotCompareService

    runs = _repository(read_only=True)
    try:
        snapshots_repo = _snapshot_repository(read_only=True)
    except typer.Exit:
        runs.close()
        raise
    try:
        baseline = _select_snapshot(snapshots_repo, baseline, "baseline")
        candidate = _select_snapshot(snapshots_repo, candidate, "candidate")
        footprint_run = _select_run(runs, footprint_run, "footprint run")
        result = SnapshotCompareService(
            runs, snapshots_repo, {PROVIDER_ID: snapshot_comparison_support()}
        ).compare(
            baseline,
            candidate,
            footprint_run,
            allow_footprint_backend_mismatch=allow_footprint_backend_mismatch,
        )
    except (SnapshotNotFoundError, RunNotFoundError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        snapshots_repo.close()
        runs.close()
    typer.echo(
        result.model_dump_json(indent=2)
        if as_json
        else _comparison_text(
            render_snapshot_comparison_summary(result),
            lambda: render_snapshot_comparison(result),
            verbose,
        )
    )


@snapshot_app.command("compare-run")
def snapshot_compare_run(
    run_id: Annotated[
        str,
        typer.Argument(
            help=f"Baseline: a stored run on a fake backend (the reference); {RUN_SELECTOR}."
        ),
    ],
    snapshot_id: Annotated[
        str,
        typer.Argument(
            help="Candidate: a stored live snapshot of the device the fake was built from; "
            f"{SNAPSHOT_SELECTOR}."
        ),
    ],
    as_json: Annotated[
        bool, typer.Option("--json", help="Print the full comparison as JSON.")
    ] = False,
    verbose: VerboseOption = False,
) -> None:
    """Report what differs from the calibration stored in RUN_ID's fake backend to SNAPSHOT_ID,
    for the run's footprint.

    The fake-to-device pairing comes from an explicit list in the provider adapter. Offline and
    read-only; nothing is stored. Deltas and date differences are live minus fake.
    """
    from qivot.adapters.qiskit_ibm.adapter_ids import PROVIDER_ID
    from qivot.adapters.qiskit_ibm.calibration import run_snapshot_comparison_support
    from qivot.cli.render_run_snapshot_compare import render_run_snapshot_comparison
    from qivot.cli.render_summary import render_run_snapshot_comparison_summary
    from qivot.services.run_snapshot_compare_service import RunSnapshotCompareService

    runs = _repository(read_only=True)
    try:
        snapshots_repo = _snapshot_repository(read_only=True)
    except typer.Exit:
        runs.close()
        raise
    try:
        run_id = _select_run(runs, run_id, "run")
        snapshot_id = _select_snapshot(snapshots_repo, snapshot_id, "snapshot")
        result = RunSnapshotCompareService(
            runs, snapshots_repo, {PROVIDER_ID: run_snapshot_comparison_support()}
        ).compare(run_id, snapshot_id)
    except (SnapshotNotFoundError, RunNotFoundError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        snapshots_repo.close()
        runs.close()
    typer.echo(
        result.model_dump_json(indent=2)
        if as_json
        else _comparison_text(
            render_run_snapshot_comparison_summary(result),
            lambda: render_run_snapshot_comparison(result),
            verbose,
        )
    )


def parse_as_of(value: str | None) -> datetime | None:
    """An ISO 8601 date-time with an explicit offset, as UTC. Anything else is a usage error
    (exit 2): a time without an offset would depend on the machine (ADR 0011, section 1)."""
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise typer.BadParameter(
            f"{value!r} is not an ISO 8601 date-time (example: 2027-01-11T06:30:00Z)",
            param_hint="'--as-of'",
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise typer.BadParameter(
            f"{value!r} has no UTC offset; add one, such as Z or +01:00 "
            "(example: 2027-01-11T06:30:00Z)",
            param_hint="'--as-of'",
        )
    return parsed.astimezone(UTC)


@snapshot_app.command("ages")
def snapshot_ages(
    snapshot_id: Annotated[
        str,
        typer.Argument(help=f"The snapshot whose provider dates are read: {SNAPSHOT_SELECTOR}."),
    ],
    footprint_run: Annotated[
        str | None,
        typer.Option(
            help="Run whose physical footprint selects the resources. It must be on the "
            "snapshot's device, or on a fake listed against that device in the provider "
            f"adapter. {RUN_SELECTOR[0].upper()}{RUN_SELECTOR[1:]}. Exactly one of "
            "--footprint-run and --workload."
        ),
    ] = None,
    workload: Annotated[
        Path | None,
        typer.Option(
            help="Pre-flight: a Python file defining a workload, compiled once, offline, "
            "against a target built from the snapshot's stored configuration and error rates. "
            "Nothing is executed. Needs the ibm extra."
        ),
    ] = None,
    entrypoint: Annotated[
        str | None,
        typer.Option(help="With --workload: the function returning the circuit (default build)."),
    ] = None,
    seed: Annotated[
        int | None,
        typer.Option(help="With --workload: transpiler seed, as for qivot run."),
    ] = None,
    seed_transpiler: Annotated[
        int | None,
        typer.Option(
            help="With --workload: transpiler seed; overrides --seed. Without either, Qivot "
            "chooses one and prints it."
        ),
    ] = None,
    optimization_level: Annotated[
        int | None,
        typer.Option(
            min=0, max=3, help="With --workload: transpiler optimization level (default 2)."
        ),
    ] = None,
    as_of: Annotated[
        str | None,
        typer.Option(
            "--as-of",
            help="Time for the ages as of: an ISO 8601 date-time with an offset, such as "
            "2027-01-11T06:30:00Z. Default: now, to the second.",
        ),
    ] = None,
    history_days: Annotated[
        int | None,
        typer.Option(
            "--history-days",
            min=1,
            help="Read stored intervals only from snapshots calibrated within this many days "
            "before the as-of time (a positive whole number). Default: all stored history up "
            "to the as-of time.",
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print the full report as JSON.")] = False,
    verbose: Annotated[
        bool,
        typer.Option(
            "--verbose",
            help="Print the summary, then every entry, exclusion and stored interval series. "
            "No effect with --json.",
        ),
    ] = False,
) -> None:
    """Report how old each calibration value of a footprint is in SNAPSHOT_ID: at the
    snapshot's first live capture, and as of a stated time, beside the intervals between
    distinct dates seen in the stored snapshots of the device. The footprint is a stored
    run's, or, with --workload, that of one offline compilation against the snapshot.

    Ages are provider dates subtracted from those times; nothing is judged. Offline and
    read-only; nothing is executed or stored.
    """
    from qivot.adapters.qiskit_ibm.adapter_ids import PROVIDER_ID
    from qivot.adapters.qiskit_ibm.calibration import footprint_age_support
    from qivot.cli.render_ages import render_ages, render_ages_summary
    from qivot.services.footprint_age_service import FootprintAgeService

    when = parse_as_of(as_of)
    compile_options = {
        "--entrypoint": entrypoint,
        "--seed": seed,
        "--seed-transpiler": seed_transpiler,
        "--optimization-level": optimization_level,
    }
    if (footprint_run is None) == (workload is None):
        raise typer.BadParameter(
            "give exactly one footprint source: --footprint-run RUN or --workload PATH",
            param_hint="'--footprint-run' / '--workload'",
        )
    if workload is not None:
        _require_ibm_extra()
        report = _preflight_ages(
            snapshot_id,
            workload,
            entrypoint or "build",
            2 if optimization_level is None else optimization_level,
            seed_transpiler if seed_transpiler is not None else seed,
            when,
            history_days,
        )
        typer.echo(
            report.model_dump_json(indent=2)
            if as_json
            else _comparison_text(render_ages_summary(report), lambda: render_ages(report), verbose)
        )
        return
    given = [name for name, value in compile_options.items() if value is not None]
    if given:
        raise typer.BadParameter(
            f"compile options are accepted only with --workload (given: {', '.join(given)})",
            param_hint="'--workload'",
        )
    assert footprint_run is not None
    runs = _repository(read_only=True)
    try:
        snapshots_repo = _snapshot_repository(read_only=True)
    except typer.Exit:
        runs.close()
        raise
    try:
        snapshot_id = _select_snapshot(snapshots_repo, snapshot_id, "snapshot")
        footprint_run = _select_run(runs, footprint_run, "footprint run")
        report = FootprintAgeService(
            runs, snapshots_repo, {PROVIDER_ID: footprint_age_support()}
        ).ages(snapshot_id, footprint_run, when, history_days)
    except (SnapshotNotFoundError, RunNotFoundError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        snapshots_repo.close()
        runs.close()
    typer.echo(
        report.model_dump_json(indent=2)
        if as_json
        else _comparison_text(render_ages_summary(report), lambda: render_ages(report), verbose)
    )


def _preflight_ages(
    snapshot_selector: str,
    workload: Path,
    entrypoint: str,
    optimization_level: int,
    seed_transpiler: int | None,
    when: datetime | None,
    history_days: int | None,
) -> FootprintAgeReport:
    """The pre-flight form of ``qivot snapshot ages`` (ADR 0011, section 7). Opens only the
    snapshot store, read-only. A workload that does not load exits 2; a compilation that
    cannot be done exits 1."""
    from qivot.adapters.qiskit_ibm.adapter_ids import PROVIDER_ID
    from qivot.adapters.qiskit_ibm.calibration import footprint_age_support
    from qivot.adapters.qiskit_ibm.preflight import IbmPreflightCompiler
    from qivot.services.footprint_age_service import PreflightAgeService

    snapshots_repo = _snapshot_repository(read_only=True)
    try:
        snapshot_id = _select_snapshot(snapshots_repo, snapshot_selector, "snapshot")
        report = PreflightAgeService(
            snapshots_repo,
            {PROVIDER_ID: footprint_age_support()},
            {PROVIDER_ID: IbmPreflightCompiler()},
        ).ages(
            snapshot_id,
            workload,
            entrypoint=entrypoint,
            optimization_level=optimization_level,
            seed_transpiler=seed_transpiler,
            as_of=when,
            history_days=history_days,
        )
    except WorkloadLoadError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    except (SnapshotNotFoundError, PreflightCompilationError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        snapshots_repo.close()
    src = report.footprint_source
    if src.kind == "compilation" and src.seed_transpiler_source == "chosen":
        chosen = src.compile_config.seed_transpiler
        typer.echo(
            f"transpiler seed: {chosen} (chosen; use --seed-transpiler {chosen} to repeat)",
            err=True,
        )
    return report


CHECK_EXIT_MET = 3
CHECK_EXIT_NOT_EVALUATED = 4


@app.command()
def check(
    file: Annotated[
        str,
        typer.Argument(help="The check file (TOML, schema qivot.checks.1).", show_default=False),
    ],
    as_of: Annotated[
        str | None,
        typer.Option(
            "--as-of",
            help="Evaluate as of this time, with an explicit UTC offset (default: now, to the "
            "second).",
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print the report as JSON.")] = False,
    verbose: Annotated[
        bool, typer.Option("--verbose", help="Add every matching resource and the limitations.")
    ] = False,
) -> None:
    """Evaluate the conditions written in FILE against stored records (ADR 0013).

    Each check prints "condition met", "condition not met" or "could not be evaluated". Exit
    code 3: at least one condition met; 0: every check evaluated and none met; 4: none met and
    at least one could not be evaluated; 2: usage error; 1: store error. Offline and
    read-only; nothing is stored, and Qivot sends no notification: act on the exit code.
    """
    from qivot.adapters.qiskit_ibm.adapter_ids import PROVIDER_ID
    from qivot.adapters.qiskit_ibm.calibration import footprint_age_support
    from qivot.cli.render_check import render_check
    from qivot.core.hashing import HASH_PREFIX, sha256_hex
    from qivot.domain.checks import CheckFileError, CheckOutcome, parse_check_file
    from qivot.services.check_service import CheckService
    from qivot.services.footprint_age_service import default_as_of

    when = parse_as_of(as_of)
    try:
        data = Path(file).read_bytes()
    except OSError as exc:
        typer.echo(f"error: cannot read check file {file}: {exc.strerror or exc}", err=True)
        raise typer.Exit(code=2) from exc
    try:
        checks = parse_check_file(data)
    except CheckFileError as exc:
        typer.echo(f"error: check file {file} is not valid:", err=True)
        for line in exc.errors:
            typer.echo(f"  {line}", err=True)
        raise typer.Exit(code=2) from exc
    runs = _repository(read_only=True)
    try:
        snapshots_repo = _snapshot_repository(read_only=True)
    except typer.Exit:
        runs.close()
        raise
    try:
        report = CheckService(runs, snapshots_repo, {PROVIDER_ID: footprint_age_support()}).check(
            checks,
            file,
            HASH_PREFIX + sha256_hex(data),
            default_as_of() if when is None else when,
            "now" if when is None else "given",
        )
    finally:
        snapshots_repo.close()
        runs.close()
    typer.echo(
        report.model_dump_json(indent=2) if as_json else render_check(report, verbose=verbose)
    )
    outcomes = {c.outcome for c in report.checks}
    if CheckOutcome.MET in outcomes:
        raise typer.Exit(code=CHECK_EXIT_MET)
    if CheckOutcome.NOT_EVALUATED in outcomes:
        raise typer.Exit(code=CHECK_EXIT_NOT_EVALUATED)


@app.command()
def where() -> None:
    """Print the path of the qci.db file that commands use. Opens nothing.

    stdout is the path alone, so that shasum -a 256 "$(qivot where)" works. stderr says where
    the path came from and whether the file exists.
    """
    location = store_location()
    typer.echo(str(location.db))
    typer.echo(f"source: {location.source}", err=True)
    if location.ignored_qci_home is not None:
        typer.echo(
            f"note: QCI_HOME ({location.ignored_qci_home}) is ignored: QIVOT_HOME is set and "
            "takes precedence",
            err=True,
        )
    typer.echo(
        "file: exists"
        if location.db.is_file()
        else "file: does not exist yet (the first command that writes creates it)",
        err=True,
    )


@app.command()
def doctor() -> None:
    """Check the installation, the saved IBM account and the store, one line per check.

    Local and read-only: no network, no IBM client, nothing written. Exit 0 when no check
    reports a problem (notes allowed), 1 otherwise.
    """
    from qivot.cli import doctor as checks

    results = checks.run_checks(checks.default_inputs())
    for check in results:
        typer.echo(check.line())
    if any(check.outcome == "problem" for check in results):
        raise typer.Exit(code=1)


def _interactive_int(
    ui: InteractiveUI,
    label: str,
    *,
    default: int | None = None,
    minimum: int | None = None,
    maximum: int | None = None,
    escape_cancels: bool = False,
) -> tuple[bool, int | None]:
    """``(True, value)``, or ``(True, default)`` for Enter on an empty line. ``(False, None)``
    after an invalid number has been shown, and for Esc when ``escape_cancels``."""
    raw = ui.prompt(label, str(default) if default is not None else None)
    if raw is None and escape_cancels:
        return False, None
    if raw is None or not raw.strip():
        return True, default
    try:
        value = int(raw)
    except ValueError:
        ui.show_output("Invalid number", f"Enter a whole number for {label}.")
        return False, None
    if minimum is not None and value < minimum:
        ui.show_output("Invalid number", f"{label} must be at least {minimum}.")
        return False, None
    if maximum is not None and value > maximum:
        ui.show_output("Invalid number", f"{label} must be at most {maximum}.")
        return False, None
    return True, value


_TARGET_SOURCES = frozenset({SnapshotSource.LIVE_CALIBRATION})
"""Snapshot sources that hold a device configuration, so a pre-flight target can be built from
them. Historical lookups have none (ADR 0008, section 3; ``SnapshotSource``). The command
still decides: for any snapshot without a configuration it reports its "not compiled" reason.
"""

AGES_PICKER_TITLE = "Snapshot · device · source · calibrated (UTC), newest first"

_SOURCE_LABELS = {
    SnapshotSource.LIVE_CALIBRATION: "live",
    SnapshotSource.HISTORICAL_LOOKUP: "historical lookup",
}


def _ages_snapshot_choices(items: Sequence[SnapshotListItem]) -> list[tuple[str, str, str]]:
    """Picker rows for ``snapshot ages``, newest calibration first (unknown dates last). Built
    from list items, which carry no raw payload."""
    oldest = datetime.min.replace(tzinfo=UTC)
    ordered = sorted(
        items,
        key=lambda item: (
            item.calibrated_at is not None,
            item.calibrated_at or oldest,
            item.snapshot_id,
        ),
        reverse=True,
    )
    return [
        (
            item.snapshot_id,
            f"{item.snapshot_id[:12]}  {item.backend_name[:13]:<13}  "
            f"{_SOURCE_LABELS.get(item.source, item.source.value):<17}  "
            + (
                item.calibrated_at.astimezone(UTC).strftime("%Y-%m-%d %H:%MZ")
                if item.calibrated_at
                else "unknown"
            ),
            f"{item.capture_count} capture(s); first captured "
            f"{item.first_captured_at.astimezone(UTC).strftime('%Y-%m-%d %H:%MZ')}",
        )
        for item in ordered
    ]


def _interactive_observables(ui: InteractiveUI) -> list[str] | None:
    raw = ui.prompt("Observables NAME=BITS[,BITS...] separated by semicolons (optional)")
    return [value.strip() for value in raw.split(";") if value.strip()] if raw else None


def interactive_hub(*, start_action: str | None = None) -> None:
    """Launch Qivot workflows in one keyboard-driven terminal panel."""
    from qivot.cli.interactive import Action, run_interactive

    def pick_run(ui: InteractiveUI, title: str, *, exclude: str | None = None) -> str | None:
        repository = _repository(read_only=True)
        try:
            items = repository.list_runs()
        finally:
            repository.close()
        choices = [
            (
                item.run_id,
                f"{item.run_id[:12]}  {item.workload_name[:16]:<16}  "
                f"{item.created_at.strftime('%Y-%m-%d %H:%M')}",
                f"{item.status.value} on {item.backend_name or 'unknown backend'}",
            )
            for item in items
            if item.run_id != exclude
        ]
        if not choices:
            if title == "Browse runs":
                ui.show_output(title, "No runs recorded yet.")
                return None
            return ui.prompt("Run ID")
        choices.append(("__enter_id__", "Enter a run ID", "Type a run ID manually"))
        chosen = ui.pick(title, choices)
        return ui.prompt("Run ID") if chosen == "__enter_id__" else chosen

    def pick_snapshot(
        ui: InteractiveUI,
        title: str,
        *,
        backend_name: str | None = None,
        exclude: str | None = None,
    ) -> str | None:
        repository = _snapshot_repository(read_only=True)
        try:
            items = repository.list_snapshots(backend_name=backend_name)
        finally:
            repository.close()
        choices = [
            (
                item.snapshot_id,
                f"{item.snapshot_id[:12]}  {item.backend_name[:18]:<18}  "
                f"{item.first_captured_at.strftime('%Y-%m-%d %H:%M')}",
                f"{item.capture_count} capture(s); calibrated "
                f"{item.calibrated_at.strftime('%Y-%m-%d') if item.calibrated_at else 'unknown'}",
            )
            for item in items
            if item.snapshot_id != exclude
        ]
        if not choices and backend_name is not None:
            reason = (
                "No other standalone calibration snapshot is stored for"
                if exclude
                else "No standalone calibration snapshots are stored for"
            )
            ui.show_output(
                title,
                f"{reason} {backend_name}. "
                "The run's own backend snapshot is available in its run menu.",
            )
            return None
        if not choices:
            return ui.prompt("Snapshot ID")
        choices.append(("__enter_id__", "Enter a snapshot ID", "Type a snapshot ID"))
        chosen = ui.pick(title, choices)
        return ui.prompt("Snapshot ID") if chosen == "__enter_id__" else chosen

    def compare_selected(ui: InteractiveUI, baseline: str | None = None) -> None:
        baseline = baseline or pick_run(ui, "Baseline run")
        candidate = pick_run(ui, "Candidate run", exclude=baseline) if baseline else None
        if not baseline or not candidate:
            return
        observables = _interactive_observables(ui)
        messages = StringIO()
        try:
            with redirect_stderr(messages):
                result = _comparison_result(
                    baseline, candidate, _parse_observables(observables or [])
                )
        except typer.Exit:
            ui.show_output("Run comparison", messages.getvalue())
            return
        except (RunNotFoundError, InvalidObservableError) as exc:
            ui.show_output("Run comparison", f"error: {exc}")
            return
        ui.show_comparison(result)

    def open_run(ui: InteractiveUI, run_id: str) -> None:
        messages = StringIO()
        try:
            with redirect_stderr(messages):
                repository = _repository(read_only=True)
                try:
                    record = repository.get(_select_run(repository, run_id, "run"))
                finally:
                    repository.close()
        except typer.Exit:
            ui.show_output("Run record", messages.getvalue())
            return
        except RunNotFoundError as exc:
            ui.show_output("Run record", f"error: {exc}")
            return

        def show_backend_snapshot(view: InteractiveUI) -> None:
            snapshot = record.backend_snapshot
            if snapshot is None:
                view.show_output("Run backend snapshot", "This run has no backend snapshot.")
                return
            calibrated = snapshot.calibrated_at.isoformat() if snapshot.calibrated_at else "unknown"
            view.show_output(
                "Run backend snapshot",
                "\n".join(
                    [
                        f"Run: {record.run_id}",
                        f"Source: {snapshot.source.value}",
                        f"Captured: {snapshot.captured_at.isoformat()}",
                        f"Calibrated: {calibrated}",
                        f"Basis gates: {', '.join(snapshot.basis_gates) or 'none'}",
                        f"Coupling edges: {len(snapshot.coupling_edges)}",
                        "This snapshot was recorded as part of the run.",
                    ]
                ),
            )

        def find_snapshots(view: InteractiveUI) -> None:
            if record.backend is None:
                view.show_output("Stored snapshots", "This run has no backend identity.")
                return
            snapshot_id = pick_snapshot(view, "Stored snapshots", backend_name=record.backend.name)
            if snapshot_id:
                view.execute("Snapshot record", lambda: snapshot_show(snapshot_id, False))

        def compare_run_snapshots(view: InteractiveUI) -> None:
            if record.backend is None:
                view.show_output("Snapshot comparison", "This run has no backend identity.")
                return
            backend_name = record.backend.name
            baseline = pick_snapshot(view, "Baseline snapshot", backend_name=backend_name)
            candidate = (
                pick_snapshot(
                    view, "Candidate snapshot", backend_name=backend_name, exclude=baseline
                )
                if baseline
                else None
            )
            if not baseline or not candidate:
                return
            as_json = view.confirm("Show JSON output?")
            view.execute(
                "Snapshot comparison",
                lambda: snapshot_compare(baseline, candidate, record.run_id, False, as_json),
            )

        ui.menu(
            f"Run {record.run_id[:12]}",
            [
                Action(
                    "View record",
                    "Open the complete saved run",
                    lambda view: view.show_output("Run record", render_run(record)),
                ),
                Action(
                    "Run backend snapshot",
                    "Calibration captured with this run",
                    show_backend_snapshot,
                ),
                Action(
                    "Stored snapshots", "Browse saved captures for this backend", find_snapshots
                ),
                Action(
                    "Compare snapshots",
                    "Use this run's footprint",
                    compare_run_snapshots,
                ),
                Action(
                    "Compare with run",
                    "Choose a candidate run",
                    lambda view: compare_selected(view, record.run_id),
                ),
                Action(
                    "View JSON",
                    "Open the full run as JSON",
                    lambda view: view.execute("Run JSON", lambda: show(record.run_id, True)),
                ),
            ],
        )

    def launch_run(ui: InteractiveUI) -> None:
        if _hub_lacks_ibm_extra(ui, "Run result"):
            return
        workload = ui.prompt("Workload Python file")
        if not workload:
            return
        backend = ui.prompt("Backend", "fake_fez")
        if not backend:
            return
        ok, seed = _interactive_int(ui, "Seed for transpiler and simulator (optional)")
        if not ok:
            return
        ok, seed_transpiler = _interactive_int(ui, "Transpiler seed override (optional)")
        if not ok:
            return
        ok, seed_simulator = _interactive_int(ui, "Simulator seed override (optional)")
        if not ok:
            return
        ok, shots = _interactive_int(ui, "Shots", default=1000, minimum=1)
        if not ok or shots is None:
            return
        ok, optimization = _interactive_int(
            ui, "Optimization level", default=2, minimum=0, maximum=3
        )
        if not ok or optimization is None:
            return
        entrypoint = ui.prompt("Workload entrypoint", "build") or "build"
        tags_text = ui.prompt("Tags key=value separated by semicolons (optional)") or ""
        tags = [item.strip() for item in tags_text.split(";") if item.strip()]
        if not ui.confirm("This will execute the workload and record a run. Continue?"):
            return
        ui.execute(
            "Run result",
            lambda: run(
                Path(workload),
                backend,
                seed,
                seed_transpiler,
                seed_simulator,
                shots,
                optimization,
                entrypoint,
                tags,
            ),
        )

    def browse_runs_action(ui: InteractiveUI) -> None:
        run_id = pick_run(ui, "Browse runs")
        if run_id:
            open_run(ui, run_id)

    def compare_runs_action(ui: InteractiveUI) -> None:
        compare_selected(ui)

    def capture_snapshot_action(ui: InteractiveUI) -> None:
        if _hub_lacks_ibm_extra(ui, "Snapshot capture"):
            return
        backend = ui.prompt("Live IBM backend name")
        if not backend:
            return
        account = ui.prompt("Saved IBM account name", ibm_live.DEFAULT_ACCOUNT)
        if not account:
            return
        if not ui.confirm("This reads live hardware calibration and records a snapshot. Continue?"):
            return
        ui.execute("Snapshot capture", lambda: snapshot_capture(backend, account))

    def export_snapshot_action(ui: InteractiveUI, snapshot_id: str | None = None) -> None:
        if _hub_lacks_ibm_extra(ui, "Snapshot export"):
            return
        snapshot_id = snapshot_id or pick_snapshot(ui, "Export snapshot")
        fixture = ui.prompt("Fixture output path") if snapshot_id else None
        if not snapshot_id or not fixture:
            return
        account = ui.prompt("Saved IBM account name", ibm_live.DEFAULT_ACCOUNT)
        if not account:
            return
        if not ui.confirm("This writes a sanitized fixture file. Continue?"):
            return
        ui.execute(
            "Snapshot export",
            lambda: snapshot_export(snapshot_id, Path(fixture), account),
        )

    def compare_snapshots_action(ui: InteractiveUI, baseline: str | None = None) -> None:
        baseline = baseline or pick_snapshot(ui, "Baseline snapshot")
        candidate = pick_snapshot(ui, "Candidate snapshot", exclude=baseline) if baseline else None
        footprint = pick_run(ui, "Footprint run") if candidate else None
        if not baseline or not candidate or not footprint:
            return
        allow_mismatch = ui.confirm("Allow footprint run from another backend?")
        as_json = ui.confirm("Show JSON output?")
        ui.execute(
            "Snapshot comparison",
            lambda: snapshot_compare(baseline, candidate, footprint, allow_mismatch, as_json),
        )

    def compare_snapshot_with_run(ui: InteractiveUI, snapshot_id: str) -> None:
        run_id = pick_run(ui, "Run for snapshot comparison")
        if run_id:
            as_json = ui.confirm("Show JSON output?")
            ui.execute(
                "Run and snapshot comparison",
                lambda: snapshot_compare_run(run_id, snapshot_id, as_json),
            )

    def pick_ages_snapshot(ui: InteractiveUI, *, new_circuit: bool) -> str | None:
        """The snapshot for ``snapshot ages``: list items only, no raw payload is read."""
        repository = _snapshot_repository(read_only=True)
        try:
            items = repository.list_snapshots()
        finally:
            repository.close()
        listed = [item for item in items if not new_circuit or item.source in _TARGET_SOURCES]
        left_out = len(items) - len(listed)
        note = (
            f"{left_out} historical lookup(s) left out: no configuration to build a target from."
            if left_out
            else None
        )
        if not listed:
            ui.show_output(
                "Calibration ages",
                note or "No calibration snapshots are stored. Capture one with Capture snapshot.",
            )
            return None
        choices = _ages_snapshot_choices(listed)
        choices.append(
            (
                "__enter_id__",
                "Enter a snapshot ID or selector",
                "A full ID, a unique prefix of 8 or more characters, or BACKEND:latest[~N]",
            )
        )
        chosen = ui.pick(AGES_PICKER_TITLE, choices, note=note)
        return ui.prompt("Snapshot ID or selector") if chosen == "__enter_id__" else chosen

    def target_problem(selector: str) -> str | None:
        """Why a new circuit cannot be compiled against this snapshot, if its source says so.
        A selector that does not resolve is left to the command, which reports it."""
        messages = StringIO()
        repository = _snapshot_repository(read_only=True)
        try:
            with redirect_stderr(messages):
                chosen = _select_snapshot(repository, selector, "snapshot")
            item = next(i for i in repository.list_snapshots() if i.snapshot_id == chosen)
        except (typer.Exit, StopIteration):
            return None
        finally:
            repository.close()
        if item.source in _TARGET_SOURCES:
            return None
        label = _SOURCE_LABELS.get(item.source, item.source.value)
        return (
            f"Snapshot {item.snapshot_id} ({item.backend_name}) is a {label}. It holds no "
            "device configuration, so no target can be built from it and a new circuit cannot "
            "be compiled against it. Choose a stored run instead, or open a live snapshot of "
            f"{item.backend_name}."
        )

    def ages_times(ui: InteractiveUI) -> tuple[str | None, int | None] | None:
        """The as-of time and history days, each defaulting as the command does; None when
        cancelled or after an invalid value has been shown."""
        raw = ui.prompt(
            "As-of time: ISO 8601 with a UTC offset, such as 2027-01-11T06:30:00Z "
            "(Enter: now, to the second)"
        )
        if raw is None:
            return None
        as_of = raw.strip() or None
        try:
            parse_as_of(as_of)
        except typer.BadParameter as exc:
            ui.show_output("Calibration ages", f"error: {exc.format_message()}")
            return None
        ok, days = _interactive_int(
            ui,
            "History days, a positive whole number (Enter: all stored history up to the as-of "
            "time)",
            minimum=1,
            escape_cancels=True,
        )
        return (as_of, days) if ok else None

    def ages_flow(ui: InteractiveUI, snapshot_id: str | None = None) -> None:
        """``qivot snapshot ages`` for a stored run or a new circuit. Without ``snapshot_id``
        the snapshot is asked for after the footprint source."""
        choice = ui.pick(
            "Calibration ages: footprint from",
            [
                ("run", "A stored run", "The physical resources a stored run used"),
                (
                    "circuit",
                    "A new circuit",
                    "A workload file compiled once, offline, against the snapshot; nothing "
                    "is executed or sent to IBM",
                ),
            ],
        )
        if choice == "run":
            run_id = pick_run(ui, "Footprint run")
            if not run_id:
                return
            run_snapshot = snapshot_id or pick_ages_snapshot(ui, new_circuit=False)
            if not run_snapshot:
                return
            times = ages_times(ui)
            if times is None:
                return
            as_of, days = times
            ui.execute(
                "Calibration ages",
                lambda: snapshot_ages(
                    run_snapshot, footprint_run=run_id, as_of=as_of, history_days=days
                ),
            )
        elif choice == "circuit":
            if _hub_lacks_ibm_extra(ui, "Calibration ages (pre-flight)"):
                return
            problem = target_problem(snapshot_id) if snapshot_id else None
            if problem:
                ui.show_output("Calibration ages", problem)
                return
            entered = ui.prompt("Workload Python file")
            if not entered:
                return
            workload = Path(entered).expanduser()
            if not workload.is_file():
                ui.show_output("Calibration ages", f"error: no workload file at {workload}")
                return
            ok, seed = _interactive_int(
                ui, "Transpiler seed (optional; Enter: Qivot chooses one)", escape_cancels=True
            )
            if not ok:
                return
            ok, level = _interactive_int(
                ui, "Optimization level", default=2, minimum=0, maximum=3, escape_cancels=True
            )
            if not ok:
                return
            entrypoint = ui.prompt("Workload entrypoint", "build")
            if entrypoint is None:
                return
            snapshot = snapshot_id or pick_ages_snapshot(ui, new_circuit=True)
            if not snapshot:
                return
            times = ages_times(ui)
            if times is None:
                return
            as_of, days = times
            if not ui.confirm(
                f"This runs the Python code in {workload} on this computer to build the "
                "circuit and compiles it offline. Nothing is sent to IBM and nothing is stored. "
                "Continue?"
            ):
                return
            ui.execute(
                "Calibration ages (pre-flight)",
                lambda: snapshot_ages(
                    snapshot,
                    workload=workload,
                    entrypoint=entrypoint,
                    seed_transpiler=seed,
                    optimization_level=level,
                    as_of=as_of,
                    history_days=days,
                ),
            )

    def browse_snapshots_action(ui: InteractiveUI) -> None:
        snapshot_id = pick_snapshot(ui, "Browse snapshots")
        if not snapshot_id:
            return
        ui.menu(
            f"Snapshot {snapshot_id[:12]}",
            [
                Action(
                    "View record",
                    "Open the saved snapshot",
                    lambda view: view.execute(
                        "Snapshot record", lambda: snapshot_show(snapshot_id, False)
                    ),
                ),
                Action(
                    "View JSON",
                    "Open the full snapshot as JSON",
                    lambda view: view.execute(
                        "Snapshot JSON", lambda: snapshot_show(snapshot_id, True)
                    ),
                ),
                Action(
                    "Export fixture",
                    "Write a sanitized fixture",
                    lambda view: export_snapshot_action(view, snapshot_id),
                ),
                Action(
                    "Compare with snapshot",
                    "Compare two captures using a run footprint",
                    lambda view: compare_snapshots_action(view, snapshot_id),
                ),
                Action(
                    "Compare with run",
                    "Compare a run's recorded calibration with this capture",
                    lambda view: compare_snapshot_with_run(view, snapshot_id),
                ),
                Action(
                    "Calibration ages",
                    "Ages of this capture's calibration for a stored run or a new circuit",
                    lambda view: ages_flow(view, snapshot_id),
                ),
            ],
        )

    actions = [
        Action("Run workload", "Execute and record a workload", launch_run),
        Action("Runs", "Browse saved runs and their related records", browse_runs_action),
        Action("Compare runs", "Compare two run records", compare_runs_action),
        Action("Snapshots", "Browse, export, and compare saved captures", browse_snapshots_action),
        Action(
            "Calibration ages",
            "How old the calibration behind a stored run or a new circuit is",
            ages_flow,
        ),
        Action("Capture snapshot", "Read and record live IBM calibration", capture_snapshot_action),
    ]
    if start_action is None:
        run_interactive(actions)
    else:
        run_interactive(actions, start_action=start_action)


def main() -> None:
    try:
        if len(sys.argv) == 1 and sys.stdin.isatty() and sys.stdout.isatty():
            _legacy_store_note()
            interactive_hub()
            return
        app()
    except QivotError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise SystemExit(1) from exc
