"""Stored re-measurement intervals in the footprint ages report (M1.6c, ADR 0011 section 3,
amendments a and e), fully offline.

History snapshots are synthetic: a small marker payload, a synthetic stamp and content hash,
and measurement rows only for the footprint's resources, with chosen dates. The history read
uses rows only, never payloads. The report's own snapshot is the committed capture, stored as
``qivot snapshot capture`` stores it.
"""

import hashlib
import json
import re
from collections.abc import Callable, Iterator
from dataclasses import fields as dataclass_fields
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event
from typer.testing import CliRunner, Result

import test_run_snapshot_compare as rsc
from qivot.adapters.qiskit_ibm.calibration import IbmMeasurementResourceIndex
from qivot.cli.app import app
from qivot.cli.render_ages import render_ages, render_ages_summary
from qivot.compare.age_history import history_window
from qivot.compare.ages import LIMITATIONS
from qivot.core.ports import HistoryRow, HistorySnapshot, MeasurementHistory
from qivot.domain import ages as ages_domain
from qivot.domain.ages import MINIMUM_DATES, AgeGroup, FootprintAgeReport, IntervalSeries
from qivot.domain.metric import EvidenceKind
from qivot.domain.run import Run
from qivot.domain.snapshot import CalibrationSnapshot, Measurement, SnapshotCapture
from qivot.storage.snapshots import SqliteSnapshotRepository
from test_cli_ages import AS_OF, LIVE_ID, RUN_ID, TORINO_RUN_ID, save, save_run
from test_cli_golden import pinned_fake_fez_run
from test_footprint_ages import CZ, QUBITS, WORDS

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
LIVE_STAMP = datetime(2026, 10, 10, 0, 19, 17, tzinfo=UTC)
"""The committed capture's ``calibrated_at``."""
START = datetime(2026, 10, 20, tzinfo=UTC)
"""Synthetic history starts here, after every date of the committed capture."""
QUBIT_PARAMETERS = (
    "T1",
    "T2",
    "init_error",
    "prob_meas0_prep1",
    "prob_meas1_prep0",
    "readout_error",
)
INDEX = IbmMeasurementResourceIndex()
PAIRS = sorted(
    [(INDEX.resource(None, (q,)), p) for q in QUBITS for p in QUBIT_PARAMETERS]
    + [(INDEX.resource("sx", (q,)), "gate_error") for q in QUBITS]
    + [(INDEX.resource("cz", pair), "gate_error") for pair in CZ]
)
"""Every stored (resource, parameter) pair of the footprint's age groups."""

Dates = Callable[[datetime], datetime | None]


@cache
def base_snapshot() -> CalibrationSnapshot:
    return rsc.live()


# --- synthetic stores ------------------------------------------------------------------------


def history_snapshot(
    calibrated: datetime, dates: Dates, *, backend: str = "ibm_fez"
) -> tuple[CalibrationSnapshot, list[Measurement], SnapshotCapture]:
    """A stored document stamped ``calibrated``, whose footprint values are dated
    ``dates(calibrated)``. Only the rows carry the dates; the payload is a marker."""
    key = f"{backend}-{calibrated.isoformat()}"
    snapshot_id = "01HIST" + hashlib.sha256(key.encode()).hexdigest()[:20].upper()
    snapshot = base_snapshot().model_copy(
        update={
            "snapshot_id": snapshot_id,
            "content_hash": "sha256:" + hashlib.sha256(key.encode()).hexdigest(),
            "backend_name": backend,
            "calibrated_at": calibrated,
            "captured_at": calibrated + HOUR,
            "provider_raw": {"synthetic_history": key},
        }
    )
    measured = dates(calibrated)
    rows = [
        Measurement(
            resource_kind="qubit" if resource.startswith("qubit/") else "gate",
            resource=resource,
            parameter=parameter,
            value=0.25,
            measured_at=measured,
        )
        for resource, parameter in PAIRS
    ]
    capture = SnapshotCapture(
        capture_id=f"CAP-{snapshot_id}", snapshot_id=snapshot_id, captured_at=calibrated + HOUR
    )
    return snapshot, rows, capture


def add_history(home: Path, stamps: list[datetime], dates: Dates, backend: str = "ibm_fez") -> None:
    repository = SqliteSnapshotRepository(home / "qci.db")
    try:
        for stamp in stamps:
            repository.save(*history_snapshot(stamp, dates, backend=backend))
    finally:
        repository.close()


def daily(calibrated: datetime) -> datetime:
    """A value re-dated once a day, at midnight."""
    return calibrated.replace(hour=0, minute=0, second=0, microsecond=0)


def same_as_stamp(calibrated: datetime) -> datetime:
    return calibrated


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A store with the committed capture and the pinned seeded fake_fez run."""
    path = tmp_path / "store"
    path.mkdir()
    monkeypatch.setenv("QIVOT_HOME", str(path))
    monkeypatch.delenv("QCI_HOME", raising=False)
    snap = rsc.live(snapshot_id=LIVE_ID)
    save(
        path,
        snap,
        SnapshotCapture(capture_id="CAP-LIVE", snapshot_id=LIVE_ID, captured_at=snap.captured_at),
    )
    save_run(path, pinned_fake_fez_run())
    yield path


def invoke(*args: str) -> Result:
    return CliRunner().invoke(app, ["snapshot", "ages", *args])


def report_of(*args: str) -> FootprintAgeReport:
    result = invoke(LIVE_ID, "--footprint-run", RUN_ID, "--json", *args)
    assert result.exit_code == 0, result.output
    return FootprintAgeReport.model_validate_json(result.stdout)


def text_of(*args: str) -> str:
    result = invoke(LIVE_ID, "--footprint-run", RUN_ID, *args)
    assert result.exit_code == 0, result.output
    return result.stdout


def group(report: FootprintAgeReport, operation: str | None, parameter: str) -> AgeGroup:
    (g,) = [x for x in report.groups if x.operation == operation and x.parameter == parameter]
    return g


def series(report: FootprintAgeReport, operation: str | None, parameter: str) -> IntervalSeries:
    g = group(report, operation, parameter)
    assert g.history is not None
    return g.history.series[0]


def iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


# --- the repository read method --------------------------------------------------------------


def test_the_read_returns_only_the_requested_pairs_of_one_device(home: Path) -> None:
    add_history(home, [START, START + DAY], same_as_stamp)
    add_history(home, [START], same_as_stamp, backend="ibm_kingston")
    repository = SqliteSnapshotRepository(home / "qci.db", read_only=True)
    try:
        wanted = [("qubit/136", "T1"), ("gate/cz/142,141", "gate_error")]
        history = repository.measurement_history("qiskit_ibm", "ibm_fez", wanted)
    finally:
        repository.close()
    assert len(history.snapshots) == 3  # the committed capture and two synthetic documents
    assert {s.calibrated_at for s in history.snapshots} == {LIVE_STAMP, START, START + DAY}
    assert {(r.resource, r.parameter) for r in history.rows} == set(wanted)
    assert len(history.rows) == 6
    # The committed capture keeps the date its payload gives.
    live_rows = [r for r in history.rows if r.snapshot_id == LIVE_ID]
    assert all(r.measured_at is not None and r.measured_at < LIVE_STAMP for r in live_rows)


def test_the_read_loads_no_raw_payload(home: Path) -> None:
    """500 snapshots: the history read selects IDs, stamps and measurement rows only."""
    add_history(home, [START + i * HOUR for i in range(499)], same_as_stamp)
    repository = SqliteSnapshotRepository(home / "qci.db", read_only=True)
    statements: list[str] = []
    engine = repository._engine
    assert engine is not None

    @event.listens_for(engine, "before_cursor_execute")
    def record(*args: Any) -> None:
        statements.append(str(args[2]))

    try:
        history = repository.measurement_history("qiskit_ibm", "ibm_fez", PAIRS)
    finally:
        repository.close()
    assert len(history.snapshots) == 500
    assert len(history.rows) == 500 * len(PAIRS)
    assert statements
    assert not [s for s in statements if "record_json" in s]
    assert {f.name for f in dataclass_fields(HistorySnapshot)} == {"snapshot_id", "calibrated_at"}
    assert {f.name for f in dataclass_fields(HistoryRow)} == {
        "snapshot_id",
        "resource",
        "parameter",
        "measured_at",
    }


def test_the_command_reads_one_payload_only(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Across the whole command, the only raw payload read is the report's own snapshot."""
    add_history(home, [START + i * HOUR for i in range(30)], same_as_stamp)
    statements: list[str] = []
    original = SqliteSnapshotRepository.__init__

    def init(self: SqliteSnapshotRepository, *args: Any, **kwargs: Any) -> None:
        original(self, *args, **kwargs)
        if self._engine is not None:
            event.listen(
                self._engine,
                "before_cursor_execute",
                lambda *a: statements.append(str(a[2])),
            )

    monkeypatch.setattr(SqliteSnapshotRepository, "__init__", init)
    report_of("--as-of", iso(START + 40 * HOUR))
    assert len([s for s in statements if "record_json" in s]) == 1


def test_a_version_2_store_opened_read_only_is_byte_unchanged(home: Path) -> None:
    add_history(home, [START, START + DAY], same_as_stamp)
    db = home / "qci.db"
    before = db.read_bytes()
    repository = SqliteSnapshotRepository(db, read_only=True)
    try:
        repository.measurement_history("qiskit_ibm", "ibm_fez", PAIRS)
    finally:
        repository.close()
    report_of("--as-of", iso(START + 2 * DAY))
    report_of("--as-of", iso(START + 2 * DAY), "--history-days", "1")
    assert db.read_bytes() == before
    assert sorted(p.name for p in home.iterdir()) == ["qci.db"]


def test_the_read_adds_no_table_column_or_index(home: Path) -> None:
    import sqlite3

    def schema() -> list[tuple[str, str]]:
        with sqlite3.connect(home / "qci.db") as conn:
            return conn.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall()

    before = schema()
    report_of("--as-of", iso(START))
    assert schema() == before


# --- series ----------------------------------------------------------------------------------


def test_four_dates_give_interval_metrics_and_three_do_not(home: Path) -> None:
    add_history(home, [START + i * DAY for i in range(3)], same_as_stamp)
    # Three synthetic dates; the committed capture adds a fourth, earlier one, so look at
    # history that starts after it.
    three = report_of("--as-of", iso(START + 3 * DAY), "--history-days", "5")
    s = series(three, None, "T1")
    assert s.distinct_dates == 3
    assert s.interval_min is None and s.interval_median is None and s.interval_max is None
    assert s.not_enough_history == (
        "not enough stored history: 3 distinct measurement dates of qubit 136 T1 in 3 stored "
        f"snapshots of ibm_fez; at least {MINIMUM_DATES} are needed."
    )

    add_history(home, [START + 3 * DAY + 6 * HOUR], same_as_stamp)
    four = report_of("--as-of", iso(START + 4 * DAY), "--history-days", "5")
    s = series(four, None, "T1")
    assert s.distinct_dates == 4 and s.not_enough_history is None
    assert s.first_date == START and s.last_date == START + 3 * DAY + 6 * HOUR
    assert s.bound == "upper"
    assert [m.value for m in (s.interval_min, s.interval_median, s.interval_max) if m] == [
        86400.0,
        86400.0,
        30 * 3600.0,
    ]
    for m in (s.interval_min, s.interval_median, s.interval_max):
        assert m is not None
        assert m.kind is EvidenceKind.CALCULATED and m.unit == "s" and m.method_version == "1"


def test_a_value_carried_over_is_one_measurement(home: Path) -> None:
    """Ten documents carrying the same date count once."""
    add_history(home, [START + i * HOUR for i in range(10)], lambda _: START - DAY)
    report = report_of("--as-of", iso(START + DAY), "--history-days", "2")
    s = series(report, "cz", "gate_error")
    assert s.snapshots_with_values == 10
    assert s.distinct_dates == 1
    assert s.first_date == s.last_date == START - DAY


def test_snapshots_and_dates_after_as_of_are_not_read(home: Path) -> None:
    add_history(home, [START + i * DAY for i in range(4)], same_as_stamp)
    # A document stamped before as_of whose values are dated after it.
    add_history(home, [START + 4 * DAY], lambda stamp: stamp + 3 * DAY)
    add_history(home, [START + 10 * DAY], same_as_stamp)  # stamped after as_of
    as_of = START + 5 * DAY
    report = report_of("--as-of", iso(as_of), "--history-days", "6")
    assert report.history_coverage is not None
    assert report.history_coverage.snapshots_read == 5
    assert report.history_coverage.latest_calibrated_at == START + 4 * DAY
    s = series(report, None, "T2")
    assert s.snapshots_with_values == 5
    assert s.distinct_dates == 4  # the date after as_of is dropped
    assert s.last_date is not None and s.last_date <= as_of


def test_the_window_bounds_are_inclusive(home: Path) -> None:
    as_of = START + 10 * DAY
    add_history(
        home,
        [as_of - 2 * DAY - timedelta(seconds=1), as_of - 2 * DAY, as_of - DAY, as_of],
        same_as_stamp,
    )
    report = report_of("--as-of", iso(as_of), "--history-days", "2")
    assert report.history_window is not None
    assert report.history_window.days == 2
    assert report.history_window.start == as_of - 2 * DAY
    assert report.history_window.end == as_of == report.as_of
    assert report.history_coverage is not None
    assert report.history_coverage.snapshots_read == 3
    assert report.history_coverage.earliest_calibrated_at == as_of - 2 * DAY


# --- amendment e: dense and sparse history -----------------------------------------------------


def mixed_store(home: Path) -> datetime:
    """Eight documents five days apart, then hourly documents for three and a half days. The
    values are re-dated daily. Returns the as-of time, the last hourly stamp."""
    sparse = [START + i * 5 * DAY for i in range(8)]
    dense_start = sparse[-1] + 2 * DAY
    dense = [dense_start + i * HOUR for i in range(84)]
    add_history(home, sparse + dense, daily)
    return dense[-1]


def test_a_mixed_store_with_and_without_a_window(home: Path) -> None:
    as_of = mixed_store(home)
    everything = report_of("--as-of", iso(as_of))
    recent = report_of("--as-of", iso(as_of), "--history-days", "3")

    assert everything.history_window is not None and everything.history_window.days is None
    assert everything.history_window.start is None
    assert everything.history_coverage is not None
    assert everything.history_coverage.snapshots_read == 1 + 8 + 84
    s = series(everything, "sx", "gate_error")
    # The committed capture's date, eight sparse dates and four daily ones: most intervals
    # are the five days between sparse documents.
    assert s.interval_median is not None and s.interval_median.value == 5 * 86400.0
    g = group(everything, None, "readout_error")
    assert g.history is not None and g.history.series_with_enough_history == 5

    assert recent.history_window is not None and recent.history_window.days == 3
    assert recent.history_coverage is not None
    assert recent.history_coverage.snapshots_read == 73
    assert recent.history_coverage.median_gap is not None
    assert recent.history_coverage.median_gap.value == 3600.0
    s = series(recent, "sx", "gate_error")
    assert s.distinct_dates == 4
    assert s.interval_median is not None and s.interval_median.value == 86400.0
    g = group(recent, "cz", "gate_error")
    assert g.history is not None
    assert g.history.median_interval_min is not None and g.history.median_interval_max is not None
    assert g.history.median_interval_min.value == g.history.median_interval_max.value == 86400.0

    # Ages do not depend on the window, and neither does the report ID.
    assert recent.age_report_id == everything.age_report_id
    assert recent.groups[0].entries == everything.groups[0].entries


def test_the_window_is_shown_in_text(home: Path) -> None:
    as_of = mixed_store(home)
    assert as_of == datetime(2026, 11, 29, 11, tzinfo=UTC)
    all_text = text_of("--as-of", iso(as_of))
    assert (
        "stored history window: all stored snapshots calibrated up to as of "
        "2026-11-29 11:00:00Z" in all_text
    )
    assert "  93 snapshots of ibm_fez read, calibrated 2026-10-10 00:19:17Z to" in all_text
    window_text = text_of("--as-of", iso(as_of), "--history-days", "3")
    assert (
        "stored history window: 3 days before as of (2026-11-26 11:00:00Z to "
        "2026-11-29 11:00:00Z)" in window_text
    )
    assert "  73 snapshots of ibm_fez read" in window_text
    assert "median gap 1.0 h, largest gap 1.0 h; a re-measurement between two stored" in (
        window_text
    )
    one_day = text_of("--as-of", iso(as_of), "--history-days", "1")
    assert "stored history window: 1 day before as of" in one_day


def test_the_window_is_shown_without_history(home: Path) -> None:
    """No parameter group: no history is read, and the window is still shown."""
    torino = pinned_fake_fez_run().model_dump(mode="json")
    torino["run_id"] = "01M16C0000000000000T0R1N00"
    torino["backend"]["name"] = "fake_torino"
    from qivot.domain.run import Run

    save_run(home, Run.model_validate(torino))
    result = invoke(LIVE_ID, "--footprint-run", torino["run_id"], "--as-of", iso(START))
    assert result.exit_code == 0, result.output
    assert "stored history window: all stored snapshots calibrated up to as of" in result.stdout
    data = json.loads(
        invoke(LIVE_ID, "--footprint-run", torino["run_id"], "--as-of", iso(START), "--json").stdout
    )
    assert data["history_window"] == {"days": None, "start": None, "end": "2026-10-20T00:00:00Z"}
    assert data["history_coverage"] is None


@pytest.mark.parametrize("value", ["0", "-1", "1.5", "seven"])
def test_history_days_must_be_a_positive_whole_number(home: Path, value: str) -> None:
    result = invoke(
        LIVE_ID, "--footprint-run", RUN_ID, "--as-of", iso(START), "--history-days", value
    )
    assert result.exit_code == 2, result.output


def test_a_default_as_of_moves_the_window_with_it(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from qivot.services import footprint_age_service

    now = datetime(2026, 10, 21, 5, 6, 7, 890, tzinfo=UTC)
    monkeypatch.setattr(footprint_age_service, "utc_now", lambda: now)
    report = report_of("--history-days", "2")
    assert report.history_window is not None
    assert report.history_window.end == now.replace(microsecond=0)
    assert report.history_window.start == now.replace(microsecond=0) - 2 * DAY


# --- coverage --------------------------------------------------------------------------------


def test_coverage_and_the_set_hash(home: Path) -> None:
    stamps = [START, START + 2 * HOUR, START + 3 * HOUR, START + 10 * HOUR]
    add_history(home, stamps, same_as_stamp)
    as_of = iso(START + DAY)
    first = report_of("--as-of", as_of, "--history-days", "1")
    c = first.history_coverage
    assert c is not None
    assert (c.provider, c.backend_name) == ("qiskit_ibm", "ibm_fez")
    assert c.snapshots_read == 4 and c.minimum_dates == MINIMUM_DATES
    assert (c.earliest_calibrated_at, c.latest_calibrated_at) == (START, START + 10 * HOUR)
    assert c.largest_gap is not None and c.largest_gap.value == 7 * 3600.0
    assert c.median_gap is not None and c.median_gap.value == 2 * 3600.0
    assert c.snapshots_without_calibrated_at == 0
    ids = sorted(
        "01HIST" + hashlib.sha256(f"ibm_fez-{s.isoformat()}".encode()).hexdigest()[:20].upper()
        for s in stamps
    )
    canonical = json.dumps(ids, separators=(",", ":"), ensure_ascii=False)
    assert c.history_snapshot_set == "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()

    add_history(home, [START + 12 * HOUR], same_as_stamp)
    second = report_of("--as-of", as_of, "--history-days", "1")
    assert second.history_coverage is not None
    assert second.history_coverage.history_snapshot_set != c.history_snapshot_set
    assert second.age_report_id == first.age_report_id


def test_snapshots_without_calibrated_at_are_counted_and_not_read(home: Path) -> None:
    add_history(home, [START, START + HOUR], same_as_stamp)
    snapshot, rows, capture = history_snapshot(START + 2 * HOUR, same_as_stamp)
    repository = SqliteSnapshotRepository(home / "qci.db")
    try:
        repository.save(snapshot.model_copy(update={"calibrated_at": None}), rows, capture)
    finally:
        repository.close()
    report = report_of("--as-of", iso(START + DAY))
    assert report.history_coverage is not None
    assert report.history_coverage.snapshots_without_calibrated_at == 1
    assert report.history_coverage.snapshots_read == 3
    assert "1 stored snapshot without calibrated_at, not read" in text_of(
        "--as-of", iso(START + DAY)
    )


def test_the_core_reads_only_the_window_it_is_given() -> None:
    """The pure window, independent of a store."""
    as_of = datetime(2027, 1, 11, 6, 30, tzinfo=UTC)
    assert history_window(as_of, None).model_dump() == {"days": None, "start": None, "end": as_of}
    assert history_window(as_of, 7).start == as_of - 7 * DAY
    empty = MeasurementHistory(snapshots=[], rows=[])
    assert empty.rows == []


# --- wording, model and layout ---------------------------------------------------------------


def test_no_ratio_expected_date_or_threshold_exists() -> None:
    names: set[str] = set()
    for model in vars(ages_domain).values():
        if isinstance(model, type) and hasattr(model, "model_fields"):
            names |= set(model.model_fields)
    tokens = {token for name in names for token in name.split("_")}
    for word in ("ratio", "expected", "threshold", "next", "cadence", "schedule", "score"):
        assert word not in tokens, word


def test_output_never_calls_an_interval_a_cadence_or_schedule(home: Path) -> None:
    as_of = mixed_store(home)
    report = report_of("--as-of", iso(as_of), "--history-days", "3")
    outputs = [
        report.model_dump_json(indent=2),
        render_ages_summary(report),
        render_ages(report),
    ]
    limitation = LIMITATIONS[4]
    for text in outputs:
        assert WORDS.search(text) is None, WORDS.search(text)
        assert "cadence" not in text.lower()
        assert "schedule" not in text.lower().replace(limitation.lower(), "")
        assert "upper bound" in text or '"bound": "upper"' in text


def test_every_interval_is_labeled_an_upper_bound(home: Path) -> None:
    as_of = mixed_store(home)
    report = report_of("--as-of", iso(as_of), "--history-days", "3")
    data = json.loads(report.model_dump_json())
    for g in data["groups"]:
        assert g["history"]["bound"] == "upper"
        for s in g["history"]["series"]:
            assert s["bound"] == "upper"
            assert s["distinct_dates"] >= MINIMUM_DATES
    summary = render_ages_summary(report)
    assert "stored interval, upper bound" in summary
    assert "each is an upper bound on the provider's interval" in summary
    verbose = render_ages(report)
    for line in verbose.splitlines():
        if re.search(r"\bmin [0-9.]+ h", line):
            assert "stored interval, upper bound" in line and "distinct dates" in line, line


def test_the_summary_table_fits_in_100_columns(home: Path) -> None:
    as_of = mixed_store(home)
    summary = text_of("--as-of", iso(as_of))
    lines = summary.splitlines()
    assert lines[1].startswith("Oldest: ")
    start = lines.index("Oldest age per parameter group (medians and interval series: --verbose):")
    table = lines[start + 1 : start + 2 + 8]
    assert table[0].split()[:6] == ["group", "n", "at", "capture", "as", "of"]
    assert all(len(line) <= 100 for line in table), max(table, key=len)
    assert all(len(line) <= 100 for line in lines[start : start + 2 + 8 + 2])
    (row,) = [line for line in table if line.lstrip().startswith("sx gate_error")]
    assert "1.0 days to 2.0 days (5 of 5)" not in row
    assert re.search(r"\b5\.\d days \(5 of 5\)", row) or "5.0 days (5 of 5)" in row, row


def test_limitation_5_is_emitted_in_order(home: Path) -> None:
    report = report_of("--as-of", iso(START))
    assert report.limitations == LIMITATIONS
    assert len(LIMITATIONS) == 7
    assert LIMITATIONS[4] == (
        "Stored re-measurement intervals come only from snapshots in this store. Documents that "
        "were not stored are not seen, so an observed interval can be longer than the "
        "provider's. They are not a schedule, and the provider can re-measure at any time."
    )
    assert LIMITATIONS[5].startswith("Relevant hardware means")
    assert LIMITATIONS[6] == "This report is never stored."


def test_every_summary_line_fits_in_100_columns(home: Path) -> None:
    as_of = mixed_store(home)
    for args in ([], ["--history-days", "3"]):
        summary = text_of("--as-of", iso(as_of), *args)
        assert all(len(line) <= 100 for line in summary.splitlines()), max(
            summary.splitlines(), key=len
        )
        assert "\u00a0" not in summary
        assert "(cz 5, measure 5, rz 5, sx 5)" in summary.replace("\n  ", " ")


def test_the_window_hint_appears_exactly_without_history_days(home: Path) -> None:
    hint = (
        "Snapshots stored at uneven spacing can lengthen these intervals; use --history-days N "
        "to choose a window."
    )
    as_of = mixed_store(home)
    without = text_of("--as-of", iso(as_of))
    assert without.replace("\n  ", " ").count(hint) == 1
    flat = without.replace("\n  ", " ")
    assert flat.index("a re-measurement between two stored snapshots is not seen") < flat.index(
        hint
    )
    for days in ("1", "3", "400"):
        assert "uneven spacing" not in text_of("--as-of", iso(as_of), "--history-days", days)
    for args in ([], ["--history-days", "3"]):
        result = invoke(LIVE_ID, "--footprint-run", RUN_ID, "--as-of", iso(as_of), "--json", *args)
        assert "uneven spacing" not in result.stdout


def test_the_window_hint_needs_a_group_with_history(home: Path) -> None:
    """Amendment f, item 7: a report without a parameter group reads no history, so the hint
    is not shown, even without --history-days."""
    as_of = mixed_store(home)
    assert "uneven spacing" in text_of("--as-of", iso(as_of))
    torino = pinned_fake_fez_run().model_dump(mode="json")
    torino["run_id"] = TORINO_RUN_ID
    torino["backend"]["name"] = "fake_torino"
    save_run(home, Run.model_validate(torino))
    result = invoke(LIVE_ID, "--footprint-run", TORINO_RUN_ID, "--as-of", iso(as_of))
    assert result.exit_code == 0, result.output
    assert "status: not_applicable" in result.stdout
    assert "stored history window: all stored snapshots" in result.stdout
    assert "uneven spacing" not in result.stdout


def test_the_window_hint_needs_a_stored_interval(home: Path) -> None:
    """Amendment f, item 7, as revised: when every series lacks enough history the table shows
    no interval, so the hint is not shown, even without --history-days."""
    only_the_capture = text_of("--as-of", AS_OF)
    assert "not enough history (0 of 5)" in only_the_capture
    assert "uneven spacing" not in only_the_capture
    as_of = mixed_store(home)
    assert "uneven spacing" in text_of("--as-of", iso(as_of))
