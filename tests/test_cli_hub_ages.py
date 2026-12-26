"""``qivot snapshot ages`` in the interactive hub (M1.6d-hub).

The hub calls the existing command function; these tests drive the real hub with key streams,
compare what it shows with the command's own output, and check that opening the snapshot
picker reads no raw payload. The pseudo-terminal tests at the end write real key bytes, as
``tests/test_cli_terminal_keys.py`` does. Fully offline: the store is built in the test from the
committed ``ibm_fez`` fixture, a synthetic lookup of it and the pinned ``fake_fez`` run.
"""

import json
import os
import re
import select
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine
from typer.testing import CliRunner

import qivot.cli.app as cli
import qivot.cli.interactive as interactive
import test_run_snapshot_compare as rsc
from qivot.adapters.qiskit_ibm.extra import EXTRA_MESSAGE
from qivot.core.hashing import hash_json, sha256_hex
from qivot.domain.backend import SnapshotSource
from qivot.domain.run import Run
from qivot.domain.snapshot import CalibrationSnapshot, SnapshotCapture
from qivot.storage.snapshots import SqliteSnapshotRepository
from test_cli_ages import (
    AS_OF,
    LIVE_ID,
    LOOKUP_ID,
    RUN_ID,
    TORINO_RUN_ID,
    lookup_snapshot,
    save,
    save_run,
)
from test_cli_golden import pinned_fake_fez_run

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
GHZ_STAR = ROOT / "examples" / "ghz_star.py"

ENTER, ESC, UP, DOWN, BACKSPACE = "ENTER", "ESC", "UP", "DOWN", "BACKSPACE"
MAIN_AGES = [DOWN] * 4 + [ENTER]
"""Main menu: Run workload, Runs, Compare runs, Snapshots, Calibration ages, Capture snapshot."""
SNAPSHOT_MENU_AGES = [DOWN] * 5 + [ENTER]
"""Snapshot menu: View record, View JSON, Export fixture, Compare with snapshot, Compare with
run, Calibration ages."""
STORED_RUN = [ENTER]
NEW_CIRCUIT = [DOWN, ENTER]
CHOSEN = re.compile(r"transpiler seed: (\d+) \(chosen; use --seed-transpiler \1 to repeat\)")


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A live snapshot (the fixture), a lookup of it calibrated one hour earlier, the pinned
    fake_fez run and the same run relabeled fake_torino (another device)."""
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
    save(
        path,
        lookup_snapshot(),
        SnapshotCapture(
            capture_id="CAP-LOOKUP",
            snapshot_id=LOOKUP_ID,
            captured_at=datetime(2026, 12, 20, 9, 30, tzinfo=UTC),
            method="historical_lookup",
            requested_before=datetime(2026, 10, 10, 1, 0, tzinfo=UTC),
        ),
    )
    torino = pinned_fake_fez_run().model_dump(mode="json")
    torino["run_id"] = TORINO_RUN_ID
    torino["backend"]["name"] = "fake_torino"
    save_run(path, pinned_fake_fez_run(), Run.model_validate(torino))
    yield path


def typed(text: str) -> list[str]:
    return [*text, ENTER]


class KeysExhausted(BaseException):
    """Raised past every ``except Exception`` in the hub, so a short key list fails loudly."""


class Hub:
    """The real hub, with a key list, captured screens and the text of every output view."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.screens: list[str] = []
        self.outputs: list[tuple[str, str]] = []
        self.calls: list[dict[str, Any]] | None = None
        self.prompts: list[str] = []
        captured: list[interactive.Action] = []
        real_run = interactive.run_interactive
        monkeypatch.setattr(interactive, "run_interactive", lambda value: captured.extend(value))
        cli.interactive_hub()
        monkeypatch.setattr(interactive, "run_interactive", real_run)
        self.actions = captured
        outputs = self.outputs
        monkeypatch.setattr(
            interactive.InteractiveUI,
            "show_output",
            lambda _self, title, output: outputs.append((title, output)),
        )
        prompts = self.prompts
        real_prompt = interactive.InteractiveUI.prompt

        def prompt(ui: interactive.InteractiveUI, label: str, default: str | None = None) -> Any:
            prompts.append(label)
            return real_prompt(ui, label, default)

        monkeypatch.setattr(interactive.InteractiveUI, "prompt", prompt)
        self._monkeypatch = monkeypatch

    def record_calls(self) -> None:
        """Replace the command with a recorder, for tests about the prompts only."""
        calls: list[dict[str, Any]] = []
        self.calls = calls

        def recorder(snapshot_id: str, **options: Any) -> None:
            calls.append({"snapshot_id": snapshot_id, **options})

        self._monkeypatch.setattr(cli, "snapshot_ages", recorder)

    def drive(self, keys: Sequence[str], *, on_key: Callable[[str], None] | None = None) -> "Hub":
        remaining = iter(keys)

        def reader() -> str:
            if on_key is not None:
                on_key(self.screens[-1])
            try:
                return next(remaining)
            except StopIteration:
                raise KeysExhausted(self.screens[-1]) from None

        interactive.run_interactive(
            self.actions, key_reader=reader, writer=self.screens.append, height=40
        )
        return self

    @property
    def last_menu(self) -> str:
        return self.screens[-2]

    def shown(self, text: str) -> bool:
        return any(text in screen for screen in self.screens)


def direct(*args: str) -> str:
    result = CliRunner().invoke(cli.app, ["snapshot", "ages", *args])
    assert result.exit_code == 0, result.output
    return result.stdout


def store_digest(home: Path) -> str:
    return sha256_hex((home / "qci.db").read_bytes())


def browse_index(snapshot_id: str) -> int:
    """Position of a snapshot in the general Snapshots picker."""
    repository = SqliteSnapshotRepository(Path(os.environ["QIVOT_HOME"]) / "qci.db", read_only=True)
    try:
        return [item.snapshot_id for item in repository.list_snapshots()].index(snapshot_id)
    finally:
        repository.close()


def open_snapshot_menu(snapshot_id: str) -> list[str]:
    return [DOWN] * 3 + [ENTER] + [DOWN] * browse_index(snapshot_id) + [ENTER]


# --- menus and the command call -----------------------------------------------------------


def test_main_menu_and_snapshot_menu_offer_calibration_ages(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub(monkeypatch)
    assert [action.label for action in hub.actions][4] == "Calibration ages"
    hub.drive([*open_snapshot_menu(LIVE_ID), *[DOWN] * 5, "q", "q"])
    assert any(
        "> Calibration ages" in screen and "Snapshot 01M16B000000" in screen
        for screen in hub.screens
    )


def test_stored_run_from_the_main_menu_shows_the_command_output(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = store_digest(home)
    hub = Hub(monkeypatch).drive([*MAIN_AGES, *STORED_RUN, ENTER, ENTER, *typed(AS_OF), ENTER, "q"])
    expected = direct(LIVE_ID, "--footprint-run", RUN_ID, "--as-of", AS_OF)
    assert hub.outputs == [("Calibration ages", expected)]
    assert store_digest(home) == before


def test_stored_run_from_the_snapshot_menu_uses_that_snapshot(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub(monkeypatch).drive(
        [
            *open_snapshot_menu(LIVE_ID),
            *SNAPSHOT_MENU_AGES,
            *STORED_RUN,
            ENTER,
            *typed(AS_OF),
            *typed("7"),
            "q",
            "q",
        ]
    )
    expected = direct(LIVE_ID, "--footprint-run", RUN_ID, "--as-of", AS_OF, "--history-days", "7")
    assert hub.outputs == [("Calibration ages", expected)]
    assert not hub.shown(cli.AGES_PICKER_TITLE)


def test_new_circuit_with_a_seed_shows_the_command_output(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = store_digest(home)
    hub = Hub(monkeypatch).drive(
        [
            *MAIN_AGES,
            *NEW_CIRCUIT,
            *typed(str(GHZ_STAR)),
            *typed("7"),
            ENTER,
            ENTER,
            ENTER,
            *typed(AS_OF),
            ENTER,
            *typed("y"),
            "q",
        ]
    )
    expected = direct(
        LIVE_ID, "--workload", str(GHZ_STAR), "--seed-transpiler", "7", "--as-of", AS_OF
    )
    assert hub.outputs == [("Calibration ages (pre-flight)", expected)]
    assert store_digest(home) == before


def test_new_circuit_without_a_seed_shows_the_seed_qivot_chose(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub(monkeypatch).drive(
        [
            *open_snapshot_menu(LIVE_ID),
            *SNAPSHOT_MENU_AGES,
            *NEW_CIRCUIT,
            *typed(str(GHZ_STAR)),
            ENTER,
            ENTER,
            ENTER,
            *typed(AS_OF),
            ENTER,
            *typed("y"),
            "q",
            "q",
        ]
    )
    [(title, output)] = hub.outputs
    assert title == "Calibration ages (pre-flight)"
    match = CHOSEN.search(output)
    assert match is not None, output
    assert f"transpiler seed {match.group(1)} (chosen)" in output
    assert "not executed" in output


def test_the_warning_comes_before_the_workload_runs(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub(monkeypatch)
    hub.record_calls()
    keys = [*MAIN_AGES, *NEW_CIRCUIT, *typed(str(GHZ_STAR)), ENTER, ENTER, ENTER, ENTER]
    hub.drive([*keys, *typed(AS_OF), ENTER, ENTER, "q"])
    assert any(
        label.startswith(f"This runs the Python code in {GHZ_STAR} on this computer")
        and "Nothing is sent to IBM and nothing is stored." in label
        for label in hub.prompts
    )
    assert hub.calls == []
    hub.drive([*keys, *typed(AS_OF), ENTER, *typed("y"), "q"])
    assert hub.calls == [
        {
            "snapshot_id": LIVE_ID,
            "workload": GHZ_STAR,
            "entrypoint": "build",
            "seed_transpiler": None,
            "optimization_level": 2,
            "as_of": AS_OF,
            "history_days": None,
        }
    ]


def test_the_prompts_pass_their_values_and_defaults_to_the_command(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub(monkeypatch)
    hub.record_calls()
    hub.drive([*MAIN_AGES, *STORED_RUN, DOWN, ENTER, DOWN, ENTER, ENTER, ENTER, "q"])
    hub.drive(
        [
            *MAIN_AGES,
            *NEW_CIRCUIT,
            *typed(str(GHZ_STAR)),
            *typed("11"),
            BACKSPACE,
            *typed("1"),
            *typed("main"),
            ENTER,
            *typed("2027-01-11T06:30:00+01:00"),
            *typed("30"),
            *typed("y"),
            "q",
        ]
    )
    assert hub.calls == [
        {
            "snapshot_id": LOOKUP_ID,
            "footprint_run": TORINO_RUN_ID,
            "as_of": None,
            "history_days": None,
        },
        {
            "snapshot_id": LIVE_ID,
            "workload": GHZ_STAR,
            "entrypoint": "main",
            "seed_transpiler": 11,
            "optimization_level": 1,
            "as_of": "2027-01-11T06:30:00+01:00",
            "history_days": 30,
        },
    ]


# --- the snapshot picker ------------------------------------------------------------------


def test_picker_labels_source_device_and_date_newest_first(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub(monkeypatch).drive([*MAIN_AGES, *STORED_RUN, ENTER, ESC, "q"])
    picker = next(s for s in hub.screens if cli.AGES_PICKER_TITLE in s)
    live = picker.index("01M16B000000  ibm_fez        live               2026-10-10 00:19Z")
    lookup = picker.index("01M16B000000  ibm_fez        historical lookup  2026-10-09 23:19Z")
    assert live < lookup
    assert "left out" not in picker


def test_new_circuit_picker_lists_only_snapshots_that_can_build_a_target(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub(monkeypatch).drive(
        [*MAIN_AGES, *NEW_CIRCUIT, *typed(str(GHZ_STAR)), ENTER, ENTER, ENTER, ESC, "q"]
    )
    picker = next(s for s in hub.screens if cli.AGES_PICKER_TITLE in s)
    assert "1 historical lookup(s) left out: no configuration to build a target from." in picker
    assert "ibm_fez        live" in picker
    assert "historical lookup  2026" not in picker


def test_snapshot_menu_on_a_lookup_says_so_before_asking_for_a_file(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub(monkeypatch).drive(
        [*open_snapshot_menu(LOOKUP_ID), *SNAPSHOT_MENU_AGES, *NEW_CIRCUIT, "q", "q"]
    )
    [(title, message)] = hub.outputs
    assert title == "Calibration ages"
    assert message.startswith(f"Snapshot {LOOKUP_ID} (ibm_fez) is a historical lookup.")
    assert "no target can be built from it" in message
    assert not hub.shown("Workload Python file")


def test_no_live_snapshot_says_why_nothing_is_listed(
    home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    only_lookup = tmp_path / "lookup-only"
    only_lookup.mkdir()
    save(
        only_lookup,
        lookup_snapshot(),
        SnapshotCapture(
            capture_id="CAP-LOOKUP",
            snapshot_id=LOOKUP_ID,
            captured_at=datetime(2026, 12, 20, 9, 30, tzinfo=UTC),
            method="historical_lookup",
            requested_before=datetime(2026, 10, 10, 1, 0, tzinfo=UTC),
        ),
    )
    monkeypatch.setenv("QIVOT_HOME", str(only_lookup))
    hub = Hub(monkeypatch).drive(
        [*MAIN_AGES, *NEW_CIRCUIT, *typed(str(GHZ_STAR)), ENTER, ENTER, ENTER, "q"]
    )
    assert hub.outputs == [
        (
            "Calibration ages",
            "1 historical lookup(s) left out: no configuration to build a target from.",
        )
    ]


def synthetic_store(home: Path, count: int, *, payload: dict[str, Any] | None = None) -> None:
    """``count`` snapshots of one device, every third a lookup, with distinct contents.
    Measurements are left out: the picker never reads them."""
    base = rsc.live().model_dump()
    raw = payload if payload is not None else {"properties": None, "configuration": None}
    repository = SqliteSnapshotRepository(home / "qci.db")
    try:
        for index in range(count):
            calibrated = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(hours=index)
            lookup = index % 3 == 0
            data = {
                **base,
                "snapshot_id": f"01SYNTH{index:019d}",
                "source": (
                    SnapshotSource.HISTORICAL_LOOKUP if lookup else SnapshotSource.LIVE_CALIBRATION
                ),
                "calibrated_at": calibrated,
                "captured_at": calibrated + timedelta(hours=1),
                "provider_raw": {**raw, "index": index},
            }
            data["content_hash"] = hash_json({"index": index, "lookup": lookup})
            snapshot = CalibrationSnapshot.model_validate(data)
            repository.save(
                snapshot,
                [],
                SnapshotCapture(
                    capture_id=f"CAP-{index}",
                    snapshot_id=snapshot.snapshot_id,
                    captured_at=calibrated + timedelta(hours=1),
                    method="historical_lookup" if lookup else "live_capture",
                    requested_before=calibrated + timedelta(minutes=30) if lookup else None,
                ),
            )
    finally:
        repository.close()


@pytest.fixture
def column_reads() -> Iterator[list[tuple[str, str]]]:
    """Every (table, column) SQLite prepares a read of, on every engine opened meanwhile."""
    reads: list[tuple[str, str]] = []

    def authorize(action: int, table: str | None, column: str | None, *_: Any) -> int:
        if action == sqlite3.SQLITE_READ and table and column:
            reads.append((table, column))
        return sqlite3.SQLITE_OK

    def on_connect(connection: Any, _record: Any) -> None:
        connection.set_authorizer(authorize)

    event.listen(Engine, "connect", on_connect)
    try:
        yield reads
    finally:
        event.remove(Engine, "connect", on_connect)


@pytest.mark.parametrize("choice", ["run", "circuit"])
def test_opening_the_picker_on_500_snapshots_reads_no_raw_payload(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    column_reads: list[tuple[str, str]],
    choice: str,
) -> None:
    synthetic_store(home, 500)
    column_reads.clear()  # saving reads record_json to find an existing content hash
    seen: dict[str, Any] = {}
    started: list[float] = []

    def on_key(screen: str) -> None:
        if "Footprint run" in screen or "Workload entrypoint" in screen:
            started[:] = [time.perf_counter()]
        if cli.AGES_PICKER_TITLE in screen and "picker" not in seen:
            seen["picker"] = screen
            seen["seconds"] = time.perf_counter() - started[0]
            seen["reads"] = list(column_reads)

    keys = (
        [*MAIN_AGES, *STORED_RUN, ENTER, ESC, "q"]
        if choice == "run"
        else [*MAIN_AGES, *NEW_CIRCUIT, *typed(str(GHZ_STAR)), ENTER, ENTER, ENTER, ESC, "q"]
    )
    Hub(monkeypatch).drive(keys, on_key=on_key)
    assert "picker" in seen
    tables = {table for table, _ in seen["reads"]}
    assert "calibration_snapshots" in tables
    assert ("calibration_snapshots", "record_json") not in seen["reads"]
    assert ("runs", "record_json") not in seen["reads"]
    assert "calibration_measurements" not in tables
    if choice == "circuit":
        assert "168 historical lookup(s) left out" in seen["picker"]
    print(f"\npicker opened on 502 snapshots in {seen['seconds'] * 1000:.0f} ms")
    # The authorizer sees a raw-payload read: the check above can fail.
    repository = SqliteSnapshotRepository(home / "qci.db", read_only=True)
    try:
        repository.get(LIVE_ID)
    finally:
        repository.close()
    assert ("calibration_snapshots", "record_json") in column_reads


# --- messages that return to the menu -----------------------------------------------------


def test_a_bad_as_of_time_is_shown_and_returns_to_the_menu(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub(monkeypatch)
    hub.record_calls()
    hub.drive([*MAIN_AGES, *STORED_RUN, ENTER, ENTER, *typed("2027-01-11T06:30:00"), "q"])
    hub.drive([*MAIN_AGES, *STORED_RUN, ENTER, ENTER, *typed("yesterday"), "q"])
    assert hub.outputs == [
        (
            "Calibration ages",
            "error: Invalid value for '--as-of': '2027-01-11T06:30:00' has no UTC offset; add "
            "one, such as Z or +01:00 (example: 2027-01-11T06:30:00Z)",
        ),
        (
            "Calibration ages",
            "error: Invalid value for '--as-of': 'yesterday' is not an ISO 8601 date-time "
            "(example: 2027-01-11T06:30:00Z)",
        ),
    ]
    assert hub.calls == []
    assert "Qivot command hub" in hub.last_menu


@pytest.mark.parametrize(
    ("days", "message"),
    [
        ("0", "must be at least 1"),
        ("-3", "must be at least 1"),
        ("week", "Enter a whole number for History days"),
    ],
)
def test_a_bad_number_of_days_is_shown_and_returns_to_the_menu(
    home: Path, monkeypatch: pytest.MonkeyPatch, days: str, message: str
) -> None:
    hub = Hub(monkeypatch)
    hub.record_calls()
    hub.drive([*MAIN_AGES, *STORED_RUN, ENTER, ENTER, ENTER, *typed(days), "q"])
    [(title, shown)] = hub.outputs
    assert title == "Invalid number"
    assert message in shown
    assert hub.calls == []


def test_a_wrong_path_is_shown_and_returns_to_the_menu(
    home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    hub = Hub(monkeypatch)
    hub.record_calls()
    missing = tmp_path / "missing.py"
    hub.drive([*MAIN_AGES, *NEW_CIRCUIT, *typed(str(missing)), "q"])
    assert hub.outputs == [("Calibration ages", f"error: no workload file at {missing}")]
    assert hub.calls == []
    assert not hub.shown("Transpiler seed")


def test_a_workload_that_does_not_load_shows_the_command_error(
    home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    workload = tmp_path / "no_build.py"
    workload.write_text("VALUE = 1\n")
    hub = Hub(monkeypatch).drive(
        [
            *MAIN_AGES,
            *NEW_CIRCUIT,
            *typed(str(workload)),
            ENTER,
            ENTER,
            ENTER,
            ENTER,
            *typed(AS_OF),
            ENTER,
            *typed("y"),
            "q",
        ]
    )
    result = CliRunner().invoke(
        cli.app, ["snapshot", "ages", LIVE_ID, "--workload", str(workload), "--as-of", AS_OF]
    )
    assert result.exit_code == 2
    assert hub.outputs == [("Calibration ages (pre-flight)", result.stderr)]
    assert "has no callable 'build'" in result.stderr


def test_without_the_ibm_extra_a_new_circuit_shows_the_message_before_any_prompt(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "missing_sdk_modules", lambda: ["qiskit"])
    before = store_digest(home)
    hub = Hub(monkeypatch).drive([*MAIN_AGES, *NEW_CIRCUIT, "q"])
    assert hub.outputs == [("Calibration ages (pre-flight)", f"error: {EXTRA_MESSAGE}\n")]
    assert hub.prompts == []
    assert store_digest(home) == before


def test_without_the_ibm_extra_a_stored_run_still_shows_its_ages(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "missing_sdk_modules", lambda: ["qiskit"])
    hub = Hub(monkeypatch).drive([*MAIN_AGES, *STORED_RUN, ENTER, ENTER, *typed(AS_OF), ENTER, "q"])
    expected = direct(LIVE_ID, "--footprint-run", RUN_ID, "--as-of", AS_OF)
    assert hub.outputs == [("Calibration ages", expected)]


@pytest.mark.parametrize(
    ("action", "title"),
    [
        ("run workload", "Run result"),
        ("capture snapshot", "Snapshot capture"),
        ("export fixture", "Snapshot export"),
    ],
)
def test_without_the_ibm_extra_each_action_that_needs_it_stops_before_any_prompt(
    home: Path, monkeypatch: pytest.MonkeyPatch, action: str, title: str
) -> None:
    keys = {
        "run workload": [ENTER],
        "capture snapshot": [DOWN] * 5 + [ENTER],
        "export fixture": [*open_snapshot_menu(LIVE_ID), DOWN, DOWN, ENTER, "q"],
    }[action]
    monkeypatch.setattr(cli, "missing_sdk_modules", lambda: ["qiskit"])
    before = store_digest(home)
    hub = Hub(monkeypatch).drive([*keys, "q"])
    assert hub.outputs == [(title, f"error: {EXTRA_MESSAGE}\n")]
    assert hub.prompts == []
    assert not hub.shown(cli.AGES_PICKER_TITLE)
    assert store_digest(home) == before


def test_with_the_ibm_extra_run_workload_asks_for_the_file_and_suggests_fake_fez(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub(monkeypatch).drive([ENTER, *typed("bell.py"), ESC, "q"])
    assert hub.prompts[:2] == ["Workload Python file", "Backend"]
    assert hub.outputs == []
    assert hub.shown("Backend [fake_fez]")


def test_a_run_from_another_device_shows_the_command_report(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub(monkeypatch).drive(
        [*MAIN_AGES, *STORED_RUN, DOWN, ENTER, ENTER, *typed(AS_OF), ENTER, "q"]
    )
    expected = direct(LIVE_ID, "--footprint-run", TORINO_RUN_ID, "--as-of", AS_OF)
    assert hub.outputs == [("Calibration ages", expected)]
    assert "status: not_applicable" in expected


# --- cancelling ---------------------------------------------------------------------------

STORED_RUN_STEPS = [
    [*MAIN_AGES],
    [*MAIN_AGES, *STORED_RUN],
    [*MAIN_AGES, *STORED_RUN, ENTER],
    [*MAIN_AGES, *STORED_RUN, ENTER, ENTER],
    [*MAIN_AGES, *STORED_RUN, ENTER, ENTER, ENTER],
]
"""Prefixes that stop at the choice, the run picker, the snapshot picker, the as-of time and the
history days."""
NEW_CIRCUIT_STEPS = [
    [*MAIN_AGES, *NEW_CIRCUIT],
    [*MAIN_AGES, *NEW_CIRCUIT, *typed(str(GHZ_STAR))],
    [*MAIN_AGES, *NEW_CIRCUIT, *typed(str(GHZ_STAR)), ENTER],
    [*MAIN_AGES, *NEW_CIRCUIT, *typed(str(GHZ_STAR)), ENTER, ENTER],
    [*MAIN_AGES, *NEW_CIRCUIT, *typed(str(GHZ_STAR)), ENTER, ENTER, ENTER],
    [*MAIN_AGES, *NEW_CIRCUIT, *typed(str(GHZ_STAR)), ENTER, ENTER, ENTER, ENTER],
    [*MAIN_AGES, *NEW_CIRCUIT, *typed(str(GHZ_STAR)), ENTER, ENTER, ENTER, ENTER, ENTER],
    [*MAIN_AGES, *NEW_CIRCUIT, *typed(str(GHZ_STAR)), ENTER, ENTER, ENTER, ENTER, ENTER, ENTER],
]
"""Prefixes that stop at the file, the seed, the optimization level, the entrypoint, the snapshot
picker, the as-of time, the history days and the confirmation."""


STEP_SCREENS = [
    "Calibration ages: footprint from",
    "Footprint run",
    cli.AGES_PICKER_TITLE,
    "As-of time",
    "History days",
    "Workload Python file",
    "Transpiler seed",
    "Optimization level",
    "Workload entrypoint",
    cli.AGES_PICKER_TITLE,
    "As-of time",
    "History days",
    "This runs the Python code in",
]


@pytest.mark.parametrize(
    ("prefix", "screen"), list(zip(STORED_RUN_STEPS + NEW_CIRCUIT_STEPS, STEP_SCREENS, strict=True))
)
def test_escape_at_each_step_returns_to_the_main_menu(
    home: Path, monkeypatch: pytest.MonkeyPatch, prefix: list[str], screen: str
) -> None:
    hub = Hub(monkeypatch)
    hub.record_calls()
    at_key: list[str] = []
    hub.drive([*prefix, ESC, "q"], on_key=at_key.append)
    assert screen in at_key[len(prefix)]
    assert hub.calls == []
    assert hub.outputs == []
    assert "Qivot command hub" in at_key[-1]


# --- real terminal ------------------------------------------------------------------------

pty_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX pseudo-terminals only")

CHILD = r"""
import signal

signal.signal(signal.SIGINT, signal.default_int_handler)

import fcntl
import json
import sys
import termios

fcntl.ioctl(0, termios.TIOCSCTTY, 0)

import qivot.cli.app as cli

mode, out = sys.argv[1], sys.argv[2]
before = termios.tcgetattr(0)
result = {"calls": []}
if mode == "record":
    cli.snapshot_ages = lambda snapshot_id, **options: result["calls"].append(snapshot_id)

sys.argv = ["qivot"]
sys.stdout.write("READY\n")
sys.stdout.flush()
try:
    cli.main()
finally:
    after = termios.tcgetattr(0)
    before[3] &= ~termios.PENDIN
    after[3] &= ~termios.PENDIN
    result["restored"] = after == before
    with open(out, "w") as handle:
        json.dump(result, handle)
"""

KEY_BYTES = {ENTER: b"\r", ESC: b"\x1b", UP: b"\x1b[A", DOWN: b"\x1b[B", BACKSPACE: b"\x7f"}


def chunks(keys: Sequence[str]) -> list[bytes]:
    """One chunk per key that waits for a screen; text and arrows are grouped. A bare Esc is
    always its own chunk, so it is not read as the start of a sequence."""
    out: list[bytes] = []
    current = b""
    for key in keys:
        if key == ESC:
            if current:
                out.append(current)
            out.append(KEY_BYTES[ESC])
            current = b""
            continue
        current += KEY_BYTES.get(key, key.encode())
        if key in (ENTER, BACKSPACE) or key in ("q", "\x03"):
            out.append(current)
            current = b""
    if current:
        out.append(current)
    return out


def terminal(
    home: Path, tmp_path: Path, keys: Sequence[str], *, mode: str = "real"
) -> tuple[dict[str, Any], int, str]:
    pty = pytest.importorskip("pty")
    master, slave = pty.openpty()
    out = tmp_path / "result.json"
    env = {
        **os.environ,
        "PYTHONPATH": str(SRC),
        "TERM": "xterm-256color",
        "QIVOT_HOME": str(home),
        "COLUMNS": "100",
        "LINES": "40",
    }
    env.pop("QCI_HOME", None)
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, mode, str(out)],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env=env,
        cwd=tmp_path,
        start_new_session=True,
    )
    os.close(slave)
    screen = bytearray()

    def drain(seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            ready, _, _ = select.select([master], [], [], 0.02)
            if ready:
                try:
                    data = os.read(master, 65536)
                except OSError:
                    return
                if not data:
                    return
                screen.extend(data)

    def settle() -> None:
        """Wait until the child has drawn and gone quiet (the pre-flight compiles)."""
        quiet_since = time.monotonic()
        size = len(screen)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            drain(0.05)
            if len(screen) != size:
                size, quiet_since = len(screen), time.monotonic()
            elif time.monotonic() - quiet_since > 0.15:
                return

    try:
        start = time.monotonic()
        while b"READY" not in screen and time.monotonic() - start < 30:
            drain(0.05)
        assert b"READY" in screen, screen.decode(errors="replace")
        settle()
        for chunk in chunks(keys):
            # Other keys wait in the terminal's buffer until read. A bare Esc must not be
            # followed at once by more bytes, and Ctrl-C acts when written, not when read.
            timed = chunk in (KEY_BYTES[ESC], b"\x03")
            if timed:
                settle()
            if child.poll() is not None:
                break
            os.write(master, chunk)
            if timed:
                settle()
            else:
                drain(0.02)
        deadline = time.monotonic() + 20
        while child.poll() is None and time.monotonic() < deadline:
            drain(0.05)
        drain(0.1)
    finally:
        if child.poll() is None:
            child.kill()
        child.wait()
        os.close(master)
    result: dict[str, Any] = json.loads(out.read_text()) if out.exists() else {}
    return result, child.returncode, screen.decode(errors="replace")


def assert_clean_exit(result: dict[str, Any], code: int, screen: str) -> None:
    assert code == 0, screen
    assert result["restored"] is True
    assert "Traceback" not in screen
    assert screen.rstrip().endswith("\x1b[?25h")


@pty_only
def test_terminal_main_menu_stored_run_report(home: Path, tmp_path: Path) -> None:
    before = store_digest(home)
    result, code, screen = terminal(
        home,
        tmp_path,
        [*MAIN_AGES, *STORED_RUN, ENTER, ENTER, *typed(AS_OF), ENTER, BACKSPACE, "q"],
    )
    assert_clean_exit(result, code, screen)
    assert "Calibration ages for the footprint of run 01R1B00000000FAKEFEZRVN000" in screen
    assert "Oldest: qubit T1, 2.0 days old as of 2026-10-11 01:12:12Z" in screen
    assert store_digest(home) == before


@pty_only
def test_terminal_main_menu_new_circuit_shows_the_chosen_seed(home: Path, tmp_path: Path) -> None:
    result, code, screen = terminal(
        home,
        tmp_path,
        [
            *MAIN_AGES,
            *NEW_CIRCUIT,
            *typed(str(GHZ_STAR)),
            ENTER,
            ENTER,
            ENTER,
            ENTER,
            *typed(AS_OF),
            ENTER,
            *typed("y"),
            BACKSPACE,
            "q",
        ],
    )
    assert_clean_exit(result, code, screen)
    assert "1 historical lookup(s) left out" in screen
    assert "Nothing is sent to IBM" in screen
    assert re.search(r"transpiler seed: \d+ \(chosen; use --seed-transpiler \d+ to", screen)


@pty_only
def test_terminal_snapshot_menu_both_choices(home: Path, tmp_path: Path) -> None:
    result, code, screen = terminal(
        home,
        tmp_path,
        [
            *open_snapshot_menu(LIVE_ID),
            *SNAPSHOT_MENU_AGES,
            *STORED_RUN,
            ENTER,
            *typed(AS_OF),
            ENTER,
            BACKSPACE,
            *SNAPSHOT_MENU_AGES,
            *NEW_CIRCUIT,
            *typed(str(GHZ_STAR)),
            *typed("7"),
            ENTER,
            ENTER,
            *typed(AS_OF),
            ENTER,
            *typed("y"),
            BACKSPACE,
            BACKSPACE,
            "q",
        ],
    )
    assert_clean_exit(result, code, screen)
    assert "Calibration ages for the footprint of run 01R1B00000000FAKEFEZRVN000" in screen
    assert "Pre-flight" in screen
    assert "transpiler seed 7 (given)" in screen
    assert "(chosen" not in screen


@pty_only
def test_terminal_snapshot_menu_on_a_lookup(home: Path, tmp_path: Path) -> None:
    result, code, screen = terminal(
        home,
        tmp_path,
        [*open_snapshot_menu(LOOKUP_ID), *SNAPSHOT_MENU_AGES, *NEW_CIRCUIT, BACKSPACE, "q", "q"],
    )
    assert_clean_exit(result, code, screen)
    assert "is a historical lookup" in screen
    assert "Workload Python file" not in screen


@pty_only
def test_terminal_escape_at_every_prompt_and_picker(home: Path, tmp_path: Path) -> None:
    # The main menu keeps its selection after a flow returns: from the second round on, Enter
    # reopens "Calibration ages", and Up reaches "Snapshots".
    keys: list[str] = []
    for round_index, prefix in enumerate(STORED_RUN_STEPS + NEW_CIRCUIT_STEPS):
        assert prefix[: len(MAIN_AGES)] == MAIN_AGES
        start = MAIN_AGES if round_index == 0 else [ENTER]
        keys += [*start, *prefix[len(MAIN_AGES) :], ESC]
    snapshots = [UP, ENTER, *[DOWN] * browse_index(LIVE_ID), ENTER]
    keys += [*snapshots, *SNAPSHOT_MENU_AGES, *NEW_CIRCUIT, ESC, "q", "q"]
    result, code, screen = terminal(home, tmp_path, keys, mode="record")
    assert_clean_exit(result, code, screen)
    assert result["calls"] == []
    assert screen.count("Calibration ages: footprint from") >= len(STORED_RUN_STEPS) + len(
        NEW_CIRCUIT_STEPS
    )


@pty_only
@pytest.mark.parametrize(
    "prefix",
    [
        [*MAIN_AGES, *STORED_RUN, ENTER],
        [*MAIN_AGES, *NEW_CIRCUIT, *typed(str(GHZ_STAR)), ENTER, ENTER, ENTER, ENTER],
    ],
    ids=["at-the-snapshot-picker", "at-the-as-of-prompt"],
)
def test_terminal_ctrl_c_in_the_ages_flow(home: Path, tmp_path: Path, prefix: list[str]) -> None:
    result, code, screen = terminal(home, tmp_path, [*prefix, "\x03"], mode="record")
    assert_clean_exit(result, code, screen)
    assert "KeyboardInterrupt" not in screen
    assert result["calls"] == []
