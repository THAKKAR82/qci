"""``qivot snapshot ages`` (M1.6b, ADR 0011 section 6): selectors, exit codes, read-only use
of the store, determinism and golden output. Fully offline.

Goldens live in ``tests/golden/ages/``: ``<case>.json`` for ``--json``, ``<case>.summary.txt``
for the default output, and ``<case>.txt`` for what ``--verbose`` adds after the summary.
Like the ``compare_run`` goldens, they use the pinned seeded ``fake_fez`` run, whose footprint
comes from the installed Qiskit transpiler. To regenerate deliberately:
``QIVOT_REGENERATE_GOLDEN=1 .venv/bin/pytest tests/test_cli_ages.py``.
"""

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner, Result

import test_run_snapshot_compare as rsc
from qivot.adapters.qiskit_ibm.calibration import extract_measurements
from qivot.cli.app import app
from qivot.core.hashing import hash_json
from qivot.domain.ages import AgeReportStatus, FootprintAgeReport
from qivot.domain.backend import SnapshotSource
from qivot.domain.run import Run
from qivot.domain.snapshot import CalibrationSnapshot, SnapshotCapture
from qivot.services import footprint_age_service
from qivot.storage.snapshots import SqliteSnapshotRepository
from qivot.storage.sqlite import SqliteRunRepository
from test_cli_golden import COMPARE_RUN_HINT, check_golden, pinned_fake_fez_run
from test_footprint_ages import WORDS

GOLDEN = Path(__file__).resolve().parent / "golden" / "ages"
RUN_ID = "01R1B00000000FAKEFEZRVN000"
LIVE_ID = "01M16B0000000000000L1VE000"
LOOKUP_ID = "01M16B00000000000L00KUP000"
TORINO_RUN_ID = "01M16B00000000000T0R1N0000"
AS_OF = "2026-10-11T01:12:12Z"
LOOKUP_STAMP = datetime(2026, 10, 9, 23, 19, 17, tzinfo=UTC)
FOOTER = "Full detail: rerun with --verbose. Machine-readable: --json.\n"
HINT = COMPARE_RUN_HINT.replace("compare_run", "ages").replace(
    "tests/test_cli_golden.py -k ages", "tests/test_cli_ages.py"
)


def lookup_snapshot() -> CalibrationSnapshot:
    """The fixture as a historical lookup would return it: no configuration (ADR 0008, D28).
    Its stamp is set one hour earlier (synthetic), so ``ibm_fez:latest`` names one snapshot."""
    base = rsc.live()
    raw = json.loads(
        json.dumps({k: v for k, v in base.provider_raw.items() if k != "configuration"})
    )
    raw["properties"]["last_update_date"] = {"$datetime": LOOKUP_STAMP.isoformat()}
    data: dict[str, Any] = {
        **base.model_dump(),
        "snapshot_id": LOOKUP_ID,
        "source": SnapshotSource.HISTORICAL_LOOKUP,
        "calibrated_at": LOOKUP_STAMP,
        "provider_raw": raw,
    }
    data["content_hash"] = hash_json(
        {
            "provider": data["provider"],
            "backend_name": data["backend_name"],
            "capture_options": data["capture_options"],
            "provider_raw": raw,
        }
    )
    return CalibrationSnapshot.model_validate(data)


def save(home: Path, snapshot: CalibrationSnapshot, *captures: SnapshotCapture) -> None:
    repository = SqliteSnapshotRepository(home / "qci.db")
    try:
        for capture in captures:
            repository.save(
                snapshot, extract_measurements(snapshot.provider_raw["properties"]), capture
            )
    finally:
        repository.close()


def save_run(home: Path, *runs: Run) -> None:
    repository = SqliteRunRepository(home / "qci.db")
    try:
        for run in runs:
            repository.save(run)
    finally:
        repository.close()


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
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
    lookup = lookup_snapshot()
    requested = datetime(2026, 10, 10, 1, 0, tzinfo=UTC)
    save(
        path,
        lookup,
        SnapshotCapture(
            capture_id="CAP-LOOKUP",
            snapshot_id=LOOKUP_ID,
            captured_at=datetime(2026, 12, 20, 9, 30, tzinfo=UTC),
            method="historical_lookup",
            requested_before=requested,
        ),
    )
    torino = pinned_fake_fez_run().model_dump(mode="json")
    torino["run_id"] = TORINO_RUN_ID
    torino["backend"]["name"] = "fake_torino"
    save_run(path, pinned_fake_fez_run(), Run.model_validate(torino))
    yield path


def invoke(*args: str) -> Result:
    return CliRunner().invoke(app, ["snapshot", "ages", *args])


def ok(*args: str) -> str:
    result = invoke(*args)
    assert result.exit_code == 0, result.output
    return result.stdout


CASES: dict[str, Callable[[], list[str]]] = {
    "fixture": lambda: [LIVE_ID, "--footprint-run", RUN_ID, "--as-of", AS_OF],
    "refused": lambda: [LIVE_ID, "--footprint-run", TORINO_RUN_ID, "--as-of", AS_OF],
}
"""No golden holds a lookup-only snapshot: no tracked JSON file may carry historical lookup
data, even synthetic (``tests/test_no_backfilled_data.py``, D29). The lookup-only case is
checked below by assertions instead."""


@pytest.mark.parametrize("case", sorted(CASES))
def test_cli_matches_golden_files(home: Path, case: str) -> None:
    args = CASES[case]()
    as_json = ok(*args, "--json")
    check_golden(GOLDEN / f"{case}.json", as_json, HINT)
    assert ok(*args, "--json", "--verbose") == as_json
    summary = ok(*args)
    check_golden(GOLDEN / f"{case}.summary.txt", summary, HINT)
    assert summary.endswith(FOOTER)
    # 30 before M1.6c: wrapping at 100 columns and the window hint add lines.
    assert len(summary.splitlines()) <= 36
    verbose = ok(*args, "--verbose")
    assert verbose.startswith(summary + "\n")
    check_golden(GOLDEN / f"{case}.txt", verbose.removeprefix(summary + "\n"), HINT)
    for text in (as_json, summary, verbose):
        assert WORDS.search(text) is None, WORDS.search(text)


def test_every_golden_file_has_a_case() -> None:
    files = sorted(p.name for p in GOLDEN.iterdir())
    assert files == sorted(f"{c}.{ext}" for c in CASES for ext in ("json", "txt", "summary.txt"))


def test_json_is_byte_identical_and_the_store_is_unchanged(home: Path) -> None:
    db = home / "qci.db"
    before = db.read_bytes()
    first = ok(LIVE_ID, "--footprint-run", RUN_ID, "--as-of", AS_OF, "--json")
    second = ok(LIVE_ID, "--footprint-run", RUN_ID, "--as-of", AS_OF, "--json")
    ok(LIVE_ID, "--footprint-run", RUN_ID, "--verbose")
    assert first == second
    assert db.read_bytes() == before
    assert sorted(p.name for p in home.iterdir()) == ["qci.db"]
    report = FootprintAgeReport.model_validate_json(first)
    assert report.status is AgeReportStatus.COMPLETE
    assert report.as_of == datetime(2026, 10, 11, 1, 12, 12, tzinfo=UTC)
    assert report.as_of_source == "given"


def test_default_as_of_is_now_truncated_to_seconds(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime(2026, 12, 25, 10, 11, 12, 987654, tzinfo=UTC)
    monkeypatch.setattr(footprint_age_service, "utc_now", lambda: now)
    report = json.loads(ok(LIVE_ID, "--footprint-run", RUN_ID, "--json"))
    assert report["as_of"] == "2026-12-25T10:11:12Z"
    assert report["as_of_source"] == "now"
    summary = ok(LIVE_ID, "--footprint-run", RUN_ID)
    assert "as of 2026-12-25 10:11:12Z (now)" in summary


def test_as_of_with_an_offset_is_read_as_utc(home: Path) -> None:
    report = json.loads(
        ok(LIVE_ID, "--footprint-run", RUN_ID, "--as-of", "2026-10-11T03:12:12+02:00", "--json")
    )
    assert report["as_of"] == "2026-10-11T01:12:12Z"
    assert report["as_of_source"] == "given"
    same = json.loads(ok(LIVE_ID, "--footprint-run", RUN_ID, "--as-of", AS_OF, "--json"))
    assert report["age_report_id"] == same["age_report_id"]


@pytest.mark.parametrize(
    "value", ["2026-10-11T01:12:12", "2026-10-11", "yesterday", "2026-13-40T00:00:00Z", ""]
)
def test_as_of_without_an_offset_or_unparsable_exits_2(home: Path, value: str) -> None:
    before = (home / "qci.db").read_bytes()
    result = invoke(LIVE_ID, "--footprint-run", RUN_ID, "--as-of", value)
    assert result.exit_code == 2, result.output
    assert "--as-of" in result.stderr or "as-of" in result.stderr
    assert result.stdout == ""
    assert (home / "qci.db").read_bytes() == before


def test_every_selector_form(home: Path) -> None:
    expected = ok(LIVE_ID, "--footprint-run", RUN_ID, "--as-of", AS_OF, "--json")
    for snapshot, run in (
        (LIVE_ID[:19], RUN_ID[:10]),
        ("ibm_fez:latest", "fake_fez:latest"),
        (LIVE_ID, "fake_fez:latest"),
    ):
        result = invoke(snapshot, "--footprint-run", run, "--as-of", AS_OF, "--json")
        assert result.exit_code == 0, result.output
        report = json.loads(result.stdout)
        assert report["footprint_source"]["run_id"] == RUN_ID
        if report["snapshot"]["snapshot_id"] == LIVE_ID:
            assert result.stdout == expected
        assert "->" in result.stderr


def test_unknown_selectors_exit_1(home: Path) -> None:
    before = (home / "qci.db").read_bytes()
    for args in (
        ("NOPE0000000000000000000000", "--footprint-run", RUN_ID),
        (LIVE_ID, "--footprint-run", "NOPE0000000000000000000000"),
        ("ibm_kingston:latest", "--footprint-run", RUN_ID),
    ):
        result = invoke(*args)
        assert result.exit_code == 1, result.output
        assert "error:" in result.stderr and result.stdout == ""
    assert (home / "qci.db").read_bytes() == before


def test_usage_errors_exit_2(home: Path) -> None:
    for args in (
        ("latest", "--footprint-run", RUN_ID),
        ("ibm_fez:latest~x", "--footprint-run", RUN_ID),
        (LIVE_ID,),
        (LIVE_ID, "--footprint-run", RUN_ID, "--allow-footprint-backend-mismatch"),
    ):
        result = invoke(*args)
        assert result.exit_code == 2, (args, result.output)


def test_a_refused_mismatch_prints_a_report_and_exits_0(home: Path) -> None:
    result = invoke(LIVE_ID, "--footprint-run", TORINO_RUN_ID, "--as-of", AS_OF, "--json")
    assert result.exit_code == 0, result.output
    report = FootprintAgeReport.model_validate_json(result.stdout)
    assert report.status is AgeReportStatus.NOT_APPLICABLE
    assert report.groups == []
    text = ok(LIVE_ID, "--footprint-run", TORINO_RUN_ID, "--as-of", AS_OF)
    assert "status: not_applicable" in text and "fake_torino" in text


def test_a_lookup_only_snapshot_from_the_store(home: Path) -> None:
    result = invoke(LOOKUP_ID, "--footprint-run", RUN_ID, "--as-of", AS_OF, "--json")
    assert result.exit_code == 0, result.output
    report = FootprintAgeReport.model_validate_json(result.stdout)
    assert report.status is AgeReportStatus.COMPLETE
    assert report.snapshot.live_captures == 0 and report.snapshot.lookup_captures == 1
    assert report.snapshot.first_live_capture_at is None
    assert report.capture_to_as_of is None
    assert report.age_at_capture_unavailable_reason is not None
    assert report.presence_checked is False
    assert all(
        e.age_at_capture is None and e.age_at_as_of is not None
        for g in report.groups
        for e in g.entries
    )
    summary = ok(LOOKUP_ID, "--footprint-run", RUN_ID, "--as-of", AS_OF)
    assert "obtained only by historical lookup" in summary
    assert "presence could not be checked" in summary
    assert "capture to as-of none" in summary
    assert WORDS.search(summary) is None


def test_the_earliest_live_capture_is_read_from_the_store(home: Path) -> None:
    snap = rsc.live(snapshot_id=LIVE_ID)
    save(
        home,
        snap,
        SnapshotCapture(
            capture_id="CAP-EARLIER",
            snapshot_id=LIVE_ID,
            captured_at=datetime(2026, 10, 10, 0, 30, tzinfo=UTC),
        ),
        SnapshotCapture(
            capture_id="CAP-LOOKUP-2",
            snapshot_id=LIVE_ID,
            captured_at=datetime(2026, 10, 9, 0, 0, tzinfo=UTC),
            method="historical_lookup",
            requested_before=datetime(2026, 10, 10, 1, 0, tzinfo=UTC),
        ),
    )
    report = json.loads(ok(LIVE_ID, "--footprint-run", RUN_ID, "--as-of", AS_OF, "--json"))
    assert report["snapshot"]["first_live_capture_at"] == "2026-10-10T00:30:00Z"
    assert report["snapshot"]["live_captures"] == 2
    assert report["snapshot"]["lookup_captures"] == 1
    assert report["capture_to_as_of"]["value"] == 24 * 3600 + 42 * 60 + 12


def test_never_creates_a_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "absent"
    monkeypatch.setenv("QIVOT_HOME", str(home))
    result = invoke(LIVE_ID, "--footprint-run", RUN_ID, "--as-of", AS_OF)
    assert result.exit_code == 1
    assert not home.exists()


def test_help_names_no_mismatch_flag() -> None:
    result = CliRunner().invoke(app, ["snapshot", "ages", "--help"])
    assert result.exit_code == 0
    assert "--footprint-run" in result.stdout and "--as-of" in result.stdout
    assert "--allow-footprint-backend-mismatch" not in result.stdout


@pytest.mark.parametrize(
    "sql",
    ["drop table snapshot_captures", "delete from schema_meta where key = 'db_schema'"],
)
def test_a_damaged_store_exits_1_and_is_not_written(home: Path, sql: str) -> None:
    import sqlite3

    db = home / "qci.db"
    connection = sqlite3.connect(db)
    connection.execute(sql)
    connection.commit()
    connection.close()
    before = db.read_bytes()
    result = invoke(LIVE_ID, "--footprint-run", RUN_ID, "--as-of", AS_OF)
    assert result.exit_code == 1, result.output
    assert "store is damaged" in result.stderr
    assert db.read_bytes() == before
