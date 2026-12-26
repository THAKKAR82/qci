"""``qivot check`` (M2a, ADR 0013): outcomes, reasons, exit codes, snapshot choice, read-only
use of the store, determinism, the output word list and golden output. Fully offline, on
made-up records (``tests/check_data.py``); no IBM data.

Goldens live in ``tests/golden/check/``. To regenerate deliberately:
``QIVOT_REGENERATE_GOLDEN=1 .venv/bin/pytest tests/test_check_cli.py``.
"""

import hashlib
import json
import re
import sqlite3
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import check_data as d
from check_data import (
    AS_OF,
    AS_OF_TEXT,
    CHECK_FILE,
    DEVICE,
    LIVE_AT,
    MISSING_RUN_ID,
    NO_FOOTPRINT_RUN_ID,
    OTHER_DEVICE_RUN_ID,
    RUN_ID,
    SNAPSHOT_ID,
    age_check,
    check_file,
    value_check,
)
from qivot.cli.app import app
from qivot.domain.backend import SnapshotSource
from qivot.services import footprint_age_service
from qivot.storage.snapshots import SqliteSnapshotRepository
from test_cli_golden import check_golden

GOLDEN = Path(__file__).resolve().parent / "golden" / "check"
HINT = "Regenerate with QIVOT_REGENERATE_GOLDEN=1 .venv/bin/pytest tests/test_check_cli.py."
WORDS = re.compile(
    r"better|worse|regress|improv|degrad|\bpass|fail|significan|verdict|caus|stale|outdated|"
    r"fresh|expired|trust|alarm|healthy",
    re.IGNORECASE,
)
"""ADR 0013 section h: the rule 8 words plus the check-specific ones."""


@dataclass(frozen=True)
class Out:
    code: int
    stdout: str
    stderr: str

    @property
    def report(self) -> dict[str, Any]:
        data = json.loads(self.stdout)
        assert isinstance(data, dict)
        return data

    def check(self, name: str) -> dict[str, Any]:
        (found,) = [c for c in self.report["checks"] if c["name"] == name]
        assert isinstance(found, dict)
        return found


def _user_strings(text: str) -> list[str]:
    """Every string the user wrote in the file, longest first."""
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return []
    found: list[str] = ["checks.toml"]

    def walk(value: object) -> None:
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)

    walk(document)
    return sorted({s for s in found if s}, key=len, reverse=True)


def assert_neutral(text: str, output: str) -> None:
    """The word list over the output, after removing the names the user wrote."""
    for written in _user_strings(text):
        output = output.replace(written, "")
    assert not WORDS.findall(output), WORDS.findall(output)


def check(text: str, *args: str) -> Out:
    """``qivot check checks.toml ARGS`` in the current directory, with the word list checked
    over its output."""
    Path("checks.toml").write_text(text, encoding="utf-8")
    result = CliRunner().invoke(app, ["check", "checks.toml", *args])
    out = Out(result.exit_code, result.stdout, result.stderr)
    assert_neutral(text, out.stdout + out.stderr)
    return out


def check_json(text: str, as_of: str = AS_OF_TEXT) -> Out:
    return check(text, "--as-of", as_of, "--json")


def all_outputs(text: str, as_of: str = AS_OF_TEXT) -> Out:
    """Text, verbose and JSON; the word list is checked over each. Returns the JSON."""
    check(text, "--as-of", as_of)
    check(text, "--as-of", as_of, "--verbose")
    return check_json(text, as_of)


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """An empty store directory as QIVOT_HOME, and a working directory for the check file."""
    path = tmp_path / "store"
    path.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("QIVOT_HOME", str(path))
    monkeypatch.chdir(work)
    yield path


@pytest.fixture
def home(store: Path) -> Path:
    d.populate(store)
    return store


def with_snapshot(store: Path, *edits: d.Edit) -> Path:
    """The footprint run and one live capture of an edited ``ibm_example`` snapshot."""
    d.save_runs(store, d.run())
    d.save_snapshot(store, d.snapshot(SNAPSHOT_ID, *edits), d.live(SNAPSHOT_ID, LIVE_AT))
    return store


# --- outcomes and exit codes -----------------------------------------------------------------


def test_golden_text_and_json(home: Path) -> None:
    text = check(CHECK_FILE, "--as-of", AS_OF_TEXT)
    assert text.code == 3
    check_golden(GOLDEN / "met.summary.txt", text.stdout, HINT)
    as_json = check_json(CHECK_FILE)
    assert as_json.code == 3
    check_golden(GOLDEN / "met.json", as_json.stdout, HINT)


def test_summary_lines_come_first_for_every_exit_code(home: Path) -> None:
    files = {
        3: CHECK_FILE,
        0: check_file(value_check("cz-low", limit=0.01)),
        4: check_file(value_check("gone", footprint_run=MISSING_RUN_ID)),
    }
    for code, text in files.items():
        out = check(text, "--as-of", AS_OF_TEXT)
        assert out.code == code
        first = out.stdout.splitlines()[:3]
        assert re.fullmatch(r"\d+ met(: .+)?", first[0])
        assert re.fullmatch(r"\d+ not met(: .+)?", first[1])
        assert re.fullmatch(r"\d+ could not be evaluated(: .+)?", first[2])


def test_exit_0_when_every_check_is_evaluated_and_none_is_met(home: Path) -> None:
    text = check_file(
        value_check("cz-low", limit=0.01), age_check("t1-age", snapshot_max_age_hours="no_limit")
    )
    out = all_outputs(text)
    assert out.code == 0
    assert out.report["summary"] == {
        "met": {"count": 0, "checks": []},
        "not_met": {"count": 2, "checks": ["cz-low", "t1-age"]},
        "not_evaluated": {"count": 0, "checks": []},
    }


def test_exit_3_with_checks_that_could_not_be_evaluated(home: Path) -> None:
    text = check_file(
        value_check("cz-error"),
        value_check("gone", footprint_run=MISSING_RUN_ID),
        age_check("elsewhere", device="ibm_nothing"),
    )
    out = check(text, "--as-of", AS_OF_TEXT)
    assert out.code == 3
    assert out.stdout.splitlines()[:3] == [
        "1 met: cz-error",
        "0 not met",
        "2 could not be evaluated: gone, elsewhere",
    ]
    report = check_json(text).report
    assert report["summary"]["not_evaluated"] == {"count": 2, "checks": ["gone", "elsewhere"]}


def test_exit_4_when_none_is_met_and_one_could_not_be_evaluated(home: Path) -> None:
    text = check_file(
        value_check("cz-low", limit=0.01), value_check("gone", footprint_run=MISSING_RUN_ID)
    )
    out = all_outputs(text)
    assert out.code == 4
    assert out.check("cz-low")["outcome"] == "not_met"
    gone = out.check("gone")
    assert gone["outcome"] == "not_evaluated"
    assert gone["reasons"] == [f"footprint run {MISSING_RUN_ID} is not in the store"]


@pytest.mark.parametrize(
    "args, message",
    [
        (["--as-of", "2027-01-12T07:00:00"], "has no UTC offset"),
        (["--as-of", "yesterday"], "is not an ISO 8601 date-time"),
    ],
)
def test_exit_2_for_a_bad_as_of_opens_no_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: list[str], message: str
) -> None:
    missing = tmp_path / "no-store"
    monkeypatch.setenv("QIVOT_HOME", str(missing))
    monkeypatch.chdir(tmp_path)
    out = check(CHECK_FILE, *args)
    assert out.code == 2
    assert message in out.stderr
    assert not missing.exists()


def test_exit_2_for_an_invalid_file_names_check_and_key_and_opens_no_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = tmp_path / "no-store"
    monkeypatch.setenv("QIVOT_HOME", str(missing))
    monkeypatch.chdir(tmp_path)
    observable = '[[check]]\nname = "ghz"\nkind = "observable"\n'
    out = check(
        check_file(value_check("v1", limit=d.Raw("inf")), observable), "--as-of", AS_OF_TEXT
    )
    assert out.code == 2
    assert out.stdout == ""
    assert out.stderr.splitlines() == [
        "error: check file checks.toml is not valid:",
        "  check 'v1': key 'limit': must be a finite number, not inf",
        "  check 'ghz': key 'kind': 'observable' is a kind of ADR 0013, and this version does "
        "not support it yet; this version evaluates 'calibration_value' and 'calibration_age'",
    ]
    assert not missing.exists()


def test_exit_2_for_a_file_that_cannot_be_read(store: Path) -> None:
    result = CliRunner().invoke(app, ["check", "no-such-file.toml"])
    assert result.exit_code == 2
    assert result.stderr.startswith("error: cannot read check file no-such-file.toml")


@pytest.mark.parametrize(
    "damage, message",
    [
        ("drop table snapshot_captures", "the snapshot store is damaged: "),
        ("delete from schema_meta where key = 'db_schema'", "the run store is damaged: "),
    ],
)
def test_exit_1_for_a_damaged_store(home: Path, damage: str, message: str) -> None:
    connection = sqlite3.connect(home / "qci.db")
    with connection:
        connection.execute(damage)
    connection.close()
    out = check(CHECK_FILE, "--as-of", AS_OF_TEXT)
    assert out.code == 1
    assert out.stdout == ""
    assert out.stderr.startswith("error: ")
    assert message in out.stderr


# --- reasons a check could not be evaluated ---------------------------------------------------


def not_evaluated(text: str, name: str, as_of: str = AS_OF_TEXT) -> dict[str, Any]:
    out = all_outputs(text, as_of)
    assert out.code == 4, out.stdout
    result = out.check(name)
    assert result["outcome"] == "not_evaluated"
    return result


def test_no_snapshot_of_the_device(home: Path) -> None:
    result = not_evaluated(check_file(value_check("x", device="ibm_nothing")), "x")
    assert result["reasons"] == ["no snapshot of ibm_nothing is stored"]
    assert result["snapshot"] is None


def test_only_historical_lookups(store: Path) -> None:
    d.save_runs(store, d.run())
    snap = d.snapshot("LOOKUP-ONLY", source=SnapshotSource.HISTORICAL_LOOKUP)
    d.save_snapshot(store, snap, d.lookup("LOOKUP-ONLY", LIVE_AT, LIVE_AT - timedelta(hours=1)))
    (reason,) = not_evaluated(check_file(value_check("x")), "x")["reasons"]
    assert reason.startswith(
        f"the 1 stored snapshot(s) of {DEVICE} were reached only by historical lookup"
    )


def test_no_live_capture_at_or_before_as_of(store: Path) -> None:
    d.save_runs(store, d.run())
    later = AS_OF + timedelta(hours=1)
    d.save_snapshot(store, d.snapshot(SNAPSHOT_ID), d.live(SNAPSHOT_ID, later))
    (reason,) = not_evaluated(check_file(value_check("x")), "x")["reasons"]
    assert reason == (
        f"no live capture of {DEVICE} at or before as of 2027-01-12T07:00:00Z; the earliest live "
        "capture is from 2027-01-12T08:00:00Z"
    )


def test_a_snapshot_older_than_its_limit(home: Path) -> None:
    as_of = (LIVE_AT + timedelta(hours=26, seconds=1)).isoformat()
    result = not_evaluated(check_file(value_check("x")), "x", as_of)
    assert result["reasons"] == [
        f"the newest live capture of {DEVICE}, of snapshot {SNAPSHOT_ID}, is from "
        "2027-01-12T06:55:00Z, 26 h 0 min 1 s before as of; the stated limit is 26 h"
    ]
    assert result["snapshot"]["snapshot_id"] == SNAPSHOT_ID


def test_a_snapshot_exactly_at_its_limit_is_used(home: Path) -> None:
    as_of = (LIVE_AT + timedelta(hours=26)).isoformat()
    out = check_json(check_file(value_check("x")), as_of)
    assert out.code == 3
    assert out.check("x")["snapshot"]["capture_to_as_of"]["value"] == 26 * 3600


def test_a_missing_footprint_run_is_named(home: Path) -> None:
    result = not_evaluated(check_file(age_check("x", footprint_run=MISSING_RUN_ID)), "x")
    assert result["reasons"] == [f"footprint run {MISSING_RUN_ID} is not in the store"]


def test_a_missing_run_and_a_missing_snapshot_are_both_given(store: Path) -> None:
    text = check_file(value_check("x", footprint_run=MISSING_RUN_ID))
    assert not_evaluated(text, "x")["reasons"] == [
        f"footprint run {MISSING_RUN_ID} is not in the store",
        f"no snapshot of {DEVICE} is stored",
    ]


def test_a_run_without_a_usable_footprint(home: Path) -> None:
    (reason,) = not_evaluated(check_file(value_check("x", footprint_run=NO_FOOTPRINT_RUN_ID)), "x")[
        "reasons"
    ]
    assert reason.startswith(f"footprint of run {NO_FOOTPRINT_RUN_ID} unavailable")


def test_a_run_of_another_device(home: Path) -> None:
    result = not_evaluated(check_file(value_check("x", footprint_run=OTHER_DEVICE_RUN_ID)), "x")
    (reason,) = result["reasons"]
    assert reason.startswith(
        f"run {OTHER_DEVICE_RUN_ID} is on ibm_other and snapshot {SNAPSHOT_ID}"
    )
    assert result["readings"] == []


def test_a_fake_run_not_listed_against_the_device(store: Path) -> None:
    fake_id = "01JEXAMPLEFAKE000000000001"
    d.save_runs(store, d.run(fake_id, backend="fake_example"))
    d.save_snapshot(store, d.snapshot(SNAPSHOT_ID), d.live(SNAPSHOT_ID, LIVE_AT))
    (reason,) = not_evaluated(check_file(value_check("x", footprint_run=fake_id)), "x")["reasons"]
    assert "fake_example has no entry in" in reason


def test_one_check_that_could_not_be_evaluated_never_stops_the_others(home: Path) -> None:
    text = check_file(
        value_check("first", footprint_run=MISSING_RUN_ID),
        value_check("second", device="ibm_nothing"),
        value_check("third", limit=0.01),
        value_check("fourth"),
    )
    out = check_json(text)
    assert [c["outcome"] for c in out.report["checks"]] == [
        "not_evaluated",
        "not_evaluated",
        "not_met",
        "met",
    ]


# --- amendment a: nothing matched is never "not met" --------------------------------------------


def test_an_operation_the_footprint_does_not_use(home: Path) -> None:
    result = not_evaluated(check_file(value_check("x", operation="ecr")), "x")
    assert result["reasons"] == [
        f"nothing matched: the footprint of run {RUN_ID} uses no operation ecr (asked for: "
        "operation ecr, parameter gate_error)"
    ]
    assert result["available"] == [
        "qubit (no operation): T1, T2, readout_error; excluded: readout_length",
        "operation cz: gate_error; excluded: gate_length",
        "operation measure: no parameter read; excluded: all",
        "operation rz: no parameter read; excluded: gate_error, gate_length",
        "operation sx: gate_error; excluded: gate_length",
    ]


@pytest.mark.parametrize(
    "table, asked",
    [
        (value_check("x", parameter="gate_eror"), "operation cz, parameter gate_eror"),
        (age_check("x", parameter="t1"), "qubit, parameter t1"),
        (value_check("x", operation=None, parameter="gate_error"), "qubit, parameter gate_error"),
    ],
)
def test_a_misspelled_parameter(home: Path, table: str, asked: str) -> None:
    result = not_evaluated(check_file(table), "x")
    assert result["reasons"] == [
        f"nothing matched: no footprint resource reports {asked} (asked for: {asked})"
    ]
    assert result["available"]
    assert result["matching_resources"] == 0


@pytest.mark.parametrize(
    "operation, parameter, reason",
    [
        ("cz", "gate_length", "configured duration, not a measured value (D24)"),
        ("rz", "gate_error", "virtual gate: rz is applied in software"),
        ("measure", "gate_error", "readout calibration is reported under the measured qubit"),
        (None, "readout_length", "configured duration, not a measured value (D24)"),
    ],
)
def test_an_excluded_parameter(
    home: Path, operation: str | None, parameter: str, reason: str
) -> None:
    table = value_check("x", operation=operation, parameter=parameter, unit="ns")
    (text,) = not_evaluated(check_file(table), "x")["reasons"]
    assert "is excluded: " in text and reason in text


# --- calibration values ------------------------------------------------------------------------


def outcome(text: str, name: str = "x", as_of: str = AS_OF_TEXT) -> dict[str, Any]:
    return all_outputs(text, as_of).check(name)


def test_a_value_exactly_at_the_limit_is_not_beyond_it(home: Path) -> None:
    assert outcome(check_file(value_check("x", limit=0.006)))["outcome"] == "not_met"
    below = check_file(value_check("x", when="any_below", limit=0.004))
    assert outcome(below)["outcome"] == "not_met"
    assert outcome(check_file(value_check("x", limit=0.0059)))["outcome"] == "met"
    assert outcome(check_file(value_check("x", when="any_below", limit=0.0041)))["outcome"] == "met"


def test_a_met_value_check_lists_the_resources_beyond_the_limit(home: Path) -> None:
    result = outcome(check_file(value_check("x")))
    assert result["outcome"] == "met"
    assert [(r["qubits"], r["value"], r["beyond_limit"]) for r in result["readings"]] == [
        ([0, 1], 0.004, False),
        ([1, 2], 0.006, True),
    ]
    assert (result["beyond_limit"], result["within_limit"], result["without_usable"]) == (1, 1, 0)
    assert result["footprint"]["run_id"] == RUN_ID
    assert result["footprint"]["qubits"] == [0, 1, 2]


def test_the_footprint_and_its_run_are_printed_for_every_evaluated_check(home: Path) -> None:
    out = check(CHECK_FILE, "--as-of", AS_OF_TEXT)
    assert out.stdout.count(f"Footprint of run {RUN_ID} on {DEVICE}: 3 qubits (0, 1, 2)") == 3


def test_a_unit_mismatch_shows_both_units(home: Path) -> None:
    result = not_evaluated(
        check_file(value_check("x", operation=None, parameter="T1", unit="ns", limit=1)), "x"
    )
    assert {r["unusable_reason"] for r in result["readings"]} == {
        'the provider\'s unit is "us" and the file states "ns"; units are never converted'
    }


def test_an_empty_provider_unit_matches_unit_empty_only(home: Path) -> None:
    result = not_evaluated(check_file(value_check("x", unit="us")), "x")
    assert {r["unusable_reason"] for r in result["readings"]} == {
        'the provider\'s unit is "" (no unit) and the file states "us"; units are never converted'
    }


def text_t1_on_qubit_0(p: dict[str, Any]) -> None:
    d.qubit_param(p, 0, "T1")["value"] = "n/a"


def test_a_text_value_is_unusable_and_never_converted(store: Path) -> None:
    with_snapshot(store, text_t1_on_qubit_0)
    table = value_check("x", operation=None, parameter="T1", unit="us", when="any_below", limit=50)
    result = not_evaluated(check_file(table), "x")
    assert (
        result["readings"][0]["unusable_reason"]
        == "text value 'n/a'; a text value is never converted"
    )
    assert result["reasons"] == [
        "1 of 3 matching resources have no usable value, and no known value is beyond the limit"
    ]


def test_a_known_value_beyond_the_limit_gives_met_and_lists_the_unknown(store: Path) -> None:
    def edit(p: dict[str, Any]) -> None:
        text_t1_on_qubit_0(p)
        d.qubit_param(p, 1, "T1")["value"] = 10
        p["qubits"][2] = [e for e in p["qubits"][2] if e["name"] != "T1"]
        del d.gate_param(p, "cz", [0, 1], "gate_error")["value"]

    with_snapshot(store, edit)
    table = value_check("x", operation=None, parameter="T1", unit="us", when="any_below", limit=50)
    out = all_outputs(check_file(table, value_check("cz")))
    assert out.code == 3
    result = out.check("x")
    assert result["outcome"] == "met"
    assert [(r["qubits"], r["beyond_limit"], r["unusable_reason"]) for r in result["readings"]] == [
        ([0], None, "text value 'n/a'; a text value is never converted"),
        ([1], True, None),
        ([2], None, "the provider does not report T1"),
    ]
    text = check(check_file(table), "--as-of", AS_OF_TEXT).stdout
    assert "  Without a usable value or age:\n    qubit 0: text value 'n/a'" in text
    assert "    qubit 2: the provider does not report T1" in text
    cz = out.check("cz")
    assert cz["outcome"] == "met"
    assert cz["readings"][0]["unusable_reason"] == (
        "no value: the provider gives none, or one that is not a finite number"
    )


# --- calibration ages --------------------------------------------------------------------------


def test_an_age_exactly_at_the_limit_is_not_older(home: Path) -> None:
    """T1 of qubits 0, 1 and 2 is dated 9, 10 and 11 h before as of."""
    assert outcome(check_file(age_check("x", older_than_hours=11)))["outcome"] == "not_met"
    met = outcome(check_file(age_check("x", older_than_hours=10)))
    assert met["outcome"] == "met"
    assert [r["beyond_limit"] for r in met["readings"]] == [False, False, True]
    assert met["readings"][2]["age_at_as_of"]["value"] == 11 * 3600


def test_an_age_check_reads_operation_dates(home: Path) -> None:
    """cz gate_error is dated 5 h before as of."""
    assert (
        outcome(
            check_file(age_check("x", operation="cz", parameter="gate_error", older_than_hours=5))
        )["outcome"]
        == "not_met"
    )
    assert (
        outcome(
            check_file(age_check("x", operation="cz", parameter="gate_error", older_than_hours=4))
        )["outcome"]
        == "met"
    )


def test_values_without_a_usable_age(store: Path) -> None:
    def edit(p: dict[str, Any]) -> None:
        del d.qubit_param(p, 1, "T1")["date"]
        d.qubit_param(p, 0, "T1")["date"] = {"$datetime": "2027-01-12T08:00:00+00:00"}

    with_snapshot(store, edit)
    result = not_evaluated(check_file(age_check("x", older_than_hours=48)), "x")
    assert [r["unusable_reason"] for r in result["readings"]] == [
        "the provider's date is after as of",
        "the provider gives no date for this value",
        None,
    ]
    assert outcome(check_file(age_check("x", older_than_hours=10)))["outcome"] == "met"


# --- the snapshot ------------------------------------------------------------------------------


def cz_error(value: float) -> d.Edit:
    def edit(p: dict[str, Any]) -> None:
        d.gate_param(p, "cz", [0, 1], "gate_error")["value"] = value

    return edit


@pytest.fixture
def several(store: Path) -> Path:
    """Four snapshots of ibm_example, told apart by the cz(0,1) error they report:

    - A (0.001): live captures 2027-01-11T06:00Z and, with the same content, 2027-01-12T06:30Z.
    - B (0.002): one live capture 2027-01-12T06:00Z.
    - C (0.003): one live capture 2027-01-12T08:00Z, after the default as of.
    - D (0.009): a historical lookup made 2027-01-12T06:59Z, calibrated 2027-01-12T06:00Z.
    """
    d.save_runs(store, d.run())
    day = datetime(2027, 1, 12, tzinfo=UTC)
    d.save_snapshot(
        store,
        d.snapshot("SNAP-A", cz_error(0.001), captured_at=day - timedelta(hours=18)),
        d.live("SNAP-A", day - timedelta(hours=18)),
        d.live("SNAP-A", day + timedelta(hours=6, minutes=30)),
    )
    d.save_snapshot(
        store,
        d.snapshot("SNAP-B", cz_error(0.002), captured_at=day + timedelta(hours=6)),
        d.live("SNAP-B", day + timedelta(hours=6)),
    )
    d.save_snapshot(
        store,
        d.snapshot("SNAP-C", cz_error(0.003), captured_at=day + timedelta(hours=8)),
        d.live("SNAP-C", day + timedelta(hours=8)),
    )
    lookup_at = day + timedelta(hours=6, minutes=59)
    d.save_snapshot(
        store,
        d.snapshot(
            "SNAP-D",
            cz_error(0.009),
            captured_at=lookup_at,
            calibrated_at=day + timedelta(hours=6),
            source=SnapshotSource.HISTORICAL_LOOKUP,
        ),
        d.lookup("SNAP-D", lookup_at, day + timedelta(hours=6, minutes=10)),
    )
    return store


@pytest.mark.parametrize(
    "as_of, chosen, value",
    [
        ("2027-01-12T07:00:00Z", "SNAP-A", 0.001),
        ("2027-01-12T06:30:00Z", "SNAP-A", 0.001),
        ("2027-01-12T06:29:59Z", "SNAP-B", 0.002),
        ("2027-01-12T05:59:59Z", "SNAP-A", 0.001),
        ("2027-01-12T09:00:00Z", "SNAP-C", 0.003),
    ],
)
def test_the_snapshot_with_the_newest_live_capture_at_or_before_as_of(
    several: Path, as_of: str, chosen: str, value: float
) -> None:
    """A later capture after as of and a newer historical lookup are never chosen; a second
    live capture of identical content counts as when Qivot last read the device."""
    result = check_json(
        check_file(value_check("x", snapshot_max_age_hours="no_limit")), as_of
    ).check("x")
    assert result["snapshot"]["snapshot_id"] == chosen
    assert result["readings"][0]["value"] == value


def test_only_the_chosen_snapshot_is_loaded_and_no_history_is_read(
    several: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Amendment f: snapshots are chosen from list items and captures; ``get`` loads only the
    chosen one, and ``measurement_history`` is never called."""
    loaded: list[str] = []
    real_get = SqliteSnapshotRepository.get

    def get(self: SqliteSnapshotRepository, snapshot_id: str) -> Any:
        loaded.append(snapshot_id)
        return real_get(self, snapshot_id)

    def history(*args: object, **kwargs: object) -> Any:
        raise AssertionError("measurement_history was called")

    monkeypatch.setattr(SqliteSnapshotRepository, "get", get)
    monkeypatch.setattr(SqliteSnapshotRepository, "measurement_history", history)
    out = check_json(
        check_file(
            value_check("x", limit=0.01, snapshot_max_age_hours="no_limit"),
            age_check("y", snapshot_max_age_hours="no_limit"),
        )
    )
    assert out.code == 0
    assert loaded == ["SNAP-A"]


# --- read-only, determinism and the clock ------------------------------------------------------


def _fingerprint(directory: Path) -> dict[str, str]:
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(directory.iterdir())
        if p.is_file()
    }


def test_the_store_is_byte_identical_after_a_check(home: Path) -> None:
    before = _fingerprint(home)
    text = check_file(
        value_check("a"),
        age_check("b"),
        value_check("c", footprint_run=MISSING_RUN_ID),
        value_check("d", device="ibm_nothing"),
    )
    all_outputs(text)
    assert _fingerprint(home) == before


def test_no_store_is_created(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missing = tmp_path / "no-store"
    monkeypatch.setenv("QIVOT_HOME", str(missing))
    monkeypatch.chdir(tmp_path)
    out = check_json(CHECK_FILE)
    assert out.code == 4
    assert out.check("cz-error")["reasons"] == [
        f"footprint run {RUN_ID} is not in the store",
        f"no snapshot of {DEVICE} is stored",
    ]
    assert not missing.exists()


def test_json_with_as_of_is_byte_identical_across_invocations(home: Path) -> None:
    first = check_json(CHECK_FILE).stdout
    second = check_json(CHECK_FILE).stdout
    assert first == second
    report = json.loads(first)
    assert report["as_of_source"] == "given"
    assert report["check_report_id"].startswith("sha256:")


def test_without_as_of_the_time_is_now_to_the_second(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime(2027, 1, 12, 7, 0, 0, 987654, tzinfo=UTC)
    monkeypatch.setattr(footprint_age_service, "utc_now", lambda: now)
    out = check(CHECK_FILE, "--json")
    assert out.report["as_of"] == "2027-01-12T07:00:00Z"
    assert out.report["as_of_source"] == "now"
    assert out.stdout == check_json(CHECK_FILE).stdout.replace('"given"', '"now"')


def test_limitations_are_in_json_and_verbose_text(home: Path) -> None:
    report = check_json(CHECK_FILE).report
    assert report["limitations"][-1].startswith("A calibration check watches the physical qubits")
    assert report["limitations"][-2] == "This outcome is not stored."
    verbose = check(CHECK_FILE, "--as-of", AS_OF_TEXT, "--verbose").stdout
    assert "Limitations:\n  - A check reports whether the condition written in the file" in verbose
    assert "Every matching resource:" in verbose


def test_the_command_works_without_the_ibm_extra(home: Path, tmp_path: Path) -> None:
    """The same output and exit code with the provider SDKs blocked."""
    from test_ibm_extra import qivot

    path = tmp_path / "work" / "checks.toml"
    path.write_text(CHECK_FILE, encoding="utf-8")
    sdk_home = tmp_path / "home"
    sdk_home.mkdir()
    args = ("check", str(path), "--as-of", AS_OF_TEXT, "--json")
    with_sdks = qivot(*args, home=sdk_home, store=home, blocked=False)
    without = qivot(*args, home=sdk_home, store=home, blocked=True)
    assert with_sdks.returncode == without.returncode == 3, without.stderr
    assert with_sdks.stdout == without.stdout
