"""A workload that calls ``sys.exit`` is a load error (exit 2), not the end of Qivot.

``QiskitWorkloadLoader`` turns ``SystemExit`` raised at import or inside the entrypoint into a
``WorkloadLoadError``, so ``qivot run``, ``qivot snapshot ages --workload`` and the interactive
hub all report it and record nothing. ``KeyboardInterrupt`` is not caught. Fully offline.
"""

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

import qivot.cli.app as cli
import test_run_snapshot_compare as rsc
from qivot.adapters.qiskit_ibm.adapter import QiskitWorkloadLoader
from qivot.core.errors import WorkloadLoadError
from qivot.domain.snapshot import SnapshotCapture
from qivot.storage.sqlite import SqliteRunRepository
from test_cli_ages import LIVE_ID, save
from test_cli_hub_ages import (
    ENTER,
    MAIN_AGES,
    NEW_CIRCUIT,
    Hub,
    assert_clean_exit,
    pty_only,
    terminal,
    typed,
)

CALLS = {"sys.exit()": "", "sys.exit(0)": "0", "sys.exit(1)": "1", "sys.exit('text')": "'text'"}
"""Each call, and how the message shows its argument."""


def workload(tmp_path: Path, call: str, where: str) -> Path:
    path = tmp_path / f"exits_{where}.py"
    body = (
        f"import sys\n{call}\n\n\ndef build():\n    return None\n"
        if where == "import"
        else f"import sys\n\n\ndef build():\n    {call}\n"
    )
    path.write_text(body)
    return path


def message(path: Path, call: str) -> str:
    return f"workload {path.resolve()}:build called sys.exit({CALLS[call]}) while loading"


CASES = [(call, where) for call in CALLS for where in ("import", "entrypoint")]
IDS = [f"{call}-at-{where}" for call, where in CASES]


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
    yield path


def runs_in(home: Path) -> list[str]:
    repository = SqliteRunRepository(home / "qci.db", read_only=True)
    try:
        return [item.run_id for item in repository.list_runs()]
    finally:
        repository.close()


@pytest.mark.parametrize(("call", "where"), CASES, ids=IDS)
def test_the_loader_turns_sys_exit_into_a_load_error(tmp_path: Path, call: str, where: str) -> None:
    path = workload(tmp_path, call, where)
    with pytest.raises(WorkloadLoadError) as raised:
        QiskitWorkloadLoader().load(path, "build")
    assert str(raised.value) == message(path, call)
    assert isinstance(raised.value.__cause__, SystemExit)
    assert not [name for name in sys.modules if name.startswith("qivot_workload_")]


@pytest.mark.parametrize("where", ["import", "entrypoint"])
def test_the_loader_lets_ctrl_c_through(tmp_path: Path, where: str) -> None:
    path = workload(tmp_path, "raise KeyboardInterrupt", where)
    with pytest.raises(KeyboardInterrupt):
        QiskitWorkloadLoader().load(path, "build")


@pytest.mark.parametrize(("call", "where"), CASES, ids=IDS)
def test_qivot_run_exits_2_and_records_nothing(
    home: Path, tmp_path: Path, call: str, where: str
) -> None:
    path = workload(tmp_path, call, where)
    result = CliRunner().invoke(
        cli.app, ["run", str(path), "--backend", "fake_sherbrooke", "--seed", "7"]
    )
    assert result.exit_code == 2, result.output
    assert result.stdout == ""
    assert result.stderr == (
        f"error: {message(path, call)}\n"
        "No run was recorded because the workload could not be loaded.\n"
    )
    assert runs_in(home) == []


@pytest.mark.parametrize(("call", "where"), CASES, ids=IDS)
def test_snapshot_ages_workload_exits_2(home: Path, tmp_path: Path, call: str, where: str) -> None:
    path = workload(tmp_path, call, where)
    result = CliRunner().invoke(
        cli.app,
        ["snapshot", "ages", LIVE_ID, "--workload", str(path), "--as-of", "2026-10-11T01:12:12Z"],
    )
    assert result.exit_code == 2, result.output
    assert result.stdout == ""
    assert result.stderr == f"error: {message(path, call)}\n"


@pytest.mark.parametrize(("call", "where"), CASES, ids=IDS)
def test_the_hub_shows_the_error_and_stays_open(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, call: str, where: str
) -> None:
    path = workload(tmp_path, call, where)
    run_workload = [ENTER, *typed(str(path)), *[ENTER] * 8, *typed("y")]
    ages = [*MAIN_AGES, *NEW_CIRCUIT, *typed(str(path)), *[ENTER] * 6, *typed("y")]
    hub = Hub(monkeypatch).drive([*run_workload, "q"])
    hub.drive([*ages, "q"])
    assert hub.outputs == [
        (
            "Run result",
            f"error: {message(path, call)}\n"
            "No run was recorded because the workload could not be loaded.\n",
        ),
        ("Calibration ages (pre-flight)", f"error: {message(path, call)}\n"),
    ]
    assert "Qivot command hub" in hub.last_menu
    assert runs_in(home) == []


@pty_only
def test_terminal_hub_stays_open_after_sys_exit(home: Path, tmp_path: Path) -> None:
    path = workload(tmp_path, "sys.exit(0)", "import")
    keys = [*MAIN_AGES, *NEW_CIRCUIT, *typed(str(path)), *[ENTER] * 6, *typed("y")]
    result, code, screen = terminal(home, tmp_path, [*keys, "BACKSPACE", "q"])
    assert_clean_exit(result, code, screen)
    assert "sys.exit(0)" in screen
    after_error = screen[screen.rindex("sys.exit(0)") :]
    assert "Qivot command hub" in after_error
