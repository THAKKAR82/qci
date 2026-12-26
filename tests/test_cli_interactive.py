"""Keyboard command hub coverage and terminal cleanup."""

import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import qivot.cli.app as cli
import qivot.cli.interactive as interactive
from conftest import make_run
from qivot.adapters.qiskit_ibm.live import DEFAULT_ACCOUNT
from qivot.domain.backend import SnapshotSource
from qivot.domain.snapshot import SnapshotListItem
from qivot.storage.sqlite import SqliteRunRepository


def _typed(*values: str) -> Iterator[str]:
    for value in values:
        yield from value
        yield "ENTER"


def _answers(values: Sequence[str | None]) -> Iterator[str]:
    keys: list[str] = []
    for value in values:
        if value:
            keys.extend(value)
        keys.append("ENTER")
    keys.append("q")
    return iter(keys)


def test_command_hub_lists_every_existing_operation(monkeypatch: pytest.MonkeyPatch) -> None:
    actions: list[interactive.Action] = []

    def capture(value: list[interactive.Action]) -> None:
        actions.extend(value)

    monkeypatch.setattr(interactive, "run_interactive", capture)
    cli.interactive_hub()

    assert [action.label for action in actions] == [
        "Run workload",
        "Runs",
        "Compare runs",
        "Snapshots",
        "Calibration ages",
        "Capture snapshot",
    ]


def test_running_qivot_without_arguments_opens_the_hub(monkeypatch: pytest.MonkeyPatch) -> None:
    class Terminal:
        @staticmethod
        def isatty() -> bool:
            return True

    launched: list[bool] = []
    monkeypatch.setattr(sys, "argv", ["qivot"])
    monkeypatch.setattr(sys, "stdin", Terminal())
    monkeypatch.setattr(sys, "stdout", Terminal())
    monkeypatch.setattr(cli, "interactive_hub", lambda: launched.append(True))

    cli.main()

    assert launched == [True]


def test_compare_without_ids_opens_the_saved_run_picker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Terminal:
        @staticmethod
        def isatty() -> bool:
            return True

    launched: list[str | None] = []
    monkeypatch.setattr(sys, "stdin", Terminal())
    monkeypatch.setattr(sys, "stdout", Terminal())
    monkeypatch.setattr(
        cli, "interactive_hub", lambda *, start_action=None: launched.append(start_action)
    )

    cli.compare(None, None)

    assert launched == ["Compare runs"]


def test_menu_selection_redraws_inline_and_restores_cursor() -> None:
    calls: list[str] = []
    screens: list[str] = []
    keys = iter(["DOWN", "ENTER", "q"])
    actions = [
        interactive.Action("First", "first action", lambda _: calls.append("first")),
        interactive.Action("Second", "second action", lambda _: calls.append("second")),
    ]

    interactive.run_interactive(actions, key_reader=lambda: next(keys), writer=screens.append)

    assert calls == ["second"]
    assert "\x1b[?25l" in screens[0]
    assert any("\x1b[" in screen and "A\r\x1b[J" in screen for screen in screens)
    assert "\x1b[?25h" in screens[-1]
    assert all("\x1b[?1049" not in screen and "\x1b[2J" not in screen for screen in screens)


def test_menu_draws_a_compact_panel_with_the_selected_description() -> None:
    screens: list[str] = []
    actions = [
        interactive.Action("First", "first action", lambda _: None),
        interactive.Action("Second", "second action", lambda _: None),
    ]

    interactive.run_interactive(actions, key_reader=lambda: "q", writer=screens.append, height=30)

    menu = screens[1]
    assert "╭ Qivot command hub" in menu
    assert "first action" in menu
    assert "second action" not in menu
    assert menu.startswith(" ")


def test_backspace_leaves_a_submenu_but_not_the_hub() -> None:
    calls: list[str] = []
    screens: list[str] = []
    keys = iter(["ENTER", "BACKSPACE", "BACKSPACE", "DOWN", "ENTER", "q"])

    def submenu(ui: interactive.InteractiveUI) -> None:
        calls.append("open")
        ui.menu("Sub", [interactive.Action("Inner", "inner action", lambda _: None)])
        calls.append("left")

    actions = [
        interactive.Action("Open", "open the submenu", submenu),
        interactive.Action("Second", "second action", lambda _: calls.append("second")),
    ]

    interactive.run_interactive(actions, key_reader=lambda: next(keys), writer=screens.append)

    assert calls == ["open", "left", "second"]
    joined = "".join(screens)
    assert "Up/Down select | Enter open | Backspace returns" in joined
    assert "Up/Down select | Enter open | q exit" in joined


def test_ctrl_c_ends_the_hub_quietly_and_restores_the_cursor() -> None:
    screens: list[str] = []

    def interrupted() -> str:
        raise KeyboardInterrupt

    interactive.run_interactive(
        [interactive.Action("First", "first action", lambda _: None)],
        key_reader=interrupted,
        writer=screens.append,
    )

    assert screens[-1] == "\x1b[?25h\n"


def test_cursor_is_restored_when_input_raises() -> None:
    screens: list[str] = []

    def broken_input() -> str:
        raise RuntimeError("stop")

    with pytest.raises(RuntimeError, match="stop"):
        interactive.run_interactive(
            [interactive.Action("First", "first action", lambda _: None)],
            key_reader=broken_input,
            writer=screens.append,
        )

    assert "\x1b[?25h" in screens[-1]


def test_result_output_scrolls_inside_the_ui() -> None:
    screens: list[str] = []
    keys = iter(["PGDN", "BACKSPACE"])
    ui = interactive.InteractiveUI(key_reader=lambda: next(keys), writer=screens.append, height=6)

    ui.show_output("Result", "\n".join(f"line-{index}" for index in range(8)))

    assert any("line-3" in screen for screen in screens)
    assert any("3-4/8" in screen for screen in screens)


def _visible_rows(screens: Sequence[str]) -> list[str]:
    """The text rows of each drawn panel, without borders."""
    return [line.strip(" │") for screen in screens for line in screen.splitlines()]


def test_long_output_expands_and_shrinks_without_changing_the_text() -> None:
    output = "\n".join(f"line-{index:02d} " + "word " * 30 for index in range(30))
    screens: list[str] = []
    keys = iter(["DOWN", "DOWN", "f", "PGDN", "f", "BACKSPACE"])
    ui = interactive.InteractiveUI(
        key_reader=lambda: next(keys), writer=screens.append, height=24, width=120
    )

    ui.show_output("Result", output)

    enter = screens.index("\x1b[?1049h\x1b[H")
    leave = screens.index("\x1b[?1049l")
    compact, expanded, shrunk = (
        [screen for screen in part if "╰" in screen]
        for part in (screens[:enter], screens[enter:leave], screens[leave:])
    )
    assert all("f expands" in screen for screen in compact + shrunk)
    assert all("f shrinks" in screen for screen in expanded)
    assert max(len(line.strip()) for line in compact[0].splitlines()) <= 88
    assert max(len(line.strip()) for line in expanded[0].splitlines()) > 110
    assert "line-01" in expanded[0].splitlines()[1]
    assert screens.count("\x1b[?1049l") == 1
    for view in (compact, expanded):
        rows = " ".join(_visible_rows(view))
        assert "line-01 word word" in rows


def test_expanded_output_shows_every_word_of_the_command_output() -> None:
    output = "\n".join(f"line-{index:02d} " + "word " * 30 for index in range(3))
    output += "\n" + "\n".join(f"tail-{index}" for index in range(20))
    screens: list[str] = []
    keys = iter(["f", *["PGDN"] * 5, "BACKSPACE"])
    ui = interactive.InteractiveUI(
        key_reader=lambda: next(keys), writer=screens.append, height=24, width=120
    )

    ui.show_output("Result", output)

    shown = " ".join(_visible_rows(screens))
    for index in range(20):
        assert f"tail-{index}" in shown
    assert shown.count("line-00 word") >= 1
    assert screens[-1] == "\x1b[?1049l"


def test_short_output_ignores_f_and_keeps_its_footer() -> None:
    screens: list[str] = []
    keys = iter(["f", "BACKSPACE"])
    ui = interactive.InteractiveUI(key_reader=lambda: next(keys), writer=screens.append, height=24)

    ui.show_output("Result", "one\ntwo")

    assert not any("1049" in screen for screen in screens)
    assert all("expands" not in screen for screen in screens)
    assert "1-2/2  ↑/↓ PgUp/PgDn scroll • Backspace returns" in screens[-1]


def test_browse_saved_run_opens_its_backend_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QIVOT_HOME", str(tmp_path))
    repository = SqliteRunRepository(tmp_path / "qci.db")
    repository.save(make_run())
    repository.close()
    actions: list[interactive.Action] = []
    monkeypatch.setattr(interactive, "run_interactive", lambda value: actions.extend(value))
    cli.interactive_hub()
    screens: list[str] = []
    keys = iter(["ENTER", "DOWN", "ENTER", "BACKSPACE", "q"])
    ui = interactive.InteractiveUI(
        key_reader=lambda: next(keys), writer=screens.append, height=24, width=90
    )

    actions[1].handler(ui)

    assert any("Source: static_fake" in screen for screen in screens)
    assert any("This snapshot was recorded as part of the run." in screen for screen in screens)


def test_compare_selects_two_saved_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QIVOT_HOME", str(tmp_path))
    repository = SqliteRunRepository(tmp_path / "qci.db")
    first = make_run("01TESTRUN00000000000000001")
    second = make_run("01TESTRUN00000000000000002")
    repository.save(first)
    repository.save(second)
    repository.close()
    calls: list[tuple[Any, ...]] = []
    shown: list[object] = []
    comparison = object()

    def get_comparison(*args: Any) -> object:
        calls.append(args)
        return comparison

    monkeypatch.setattr(cli, "_comparison_result", get_comparison)
    monkeypatch.setattr(
        interactive.InteractiveUI, "show_comparison", lambda _, value: shown.append(value)
    )
    actions: list[interactive.Action] = []
    monkeypatch.setattr(interactive, "run_interactive", lambda value: actions.extend(value))
    cli.interactive_hub()
    keys = iter(["ENTER", "ENTER", "ENTER"])
    ui = interactive.InteractiveUI(key_reader=lambda: next(keys), writer=lambda _: None, height=24)

    actions[2].handler(ui)

    assert len(calls) == 1
    assert {calls[0][0], calls[0][1]} == {first.run_id, second.run_id}
    assert calls[0][2] == []
    assert shown == [comparison]


def test_run_menu_lists_separately_stored_snapshots_for_its_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QIVOT_HOME", str(tmp_path))
    repository = SqliteRunRepository(tmp_path / "qci.db")
    run = make_run()
    repository.save(run)
    repository.close()
    found_backend: list[str | None] = []

    class Snapshots:
        def list_snapshots(self, backend_name: str | None = None) -> list[SnapshotListItem]:
            found_backend.append(backend_name)
            return [
                SnapshotListItem(
                    snapshot_id="snapshot-1",
                    provider="stub",
                    backend_name="stub_backend",
                    source=SnapshotSource.LIVE_CALIBRATION,
                    calibrated_at=run.created_at,
                    first_captured_at=run.created_at,
                    last_captured_at=run.created_at,
                    capture_count=1,
                )
            ]

        def close(self) -> None:
            pass

    monkeypatch.setattr(cli, "_snapshot_repository", lambda **_: Snapshots())
    shown: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        cli, "snapshot_show", lambda snapshot_id, as_json: shown.append((snapshot_id, as_json))
    )
    actions: list[interactive.Action] = []
    monkeypatch.setattr(interactive, "run_interactive", lambda value: actions.extend(value))
    cli.interactive_hub()
    keys = iter(["ENTER", "DOWN", "DOWN", "ENTER", "ENTER", "BACKSPACE", "q"])
    ui = interactive.InteractiveUI(key_reader=lambda: next(keys), writer=lambda _: None, height=24)

    actions[1].handler(ui)

    assert found_backend == ["stub_backend"]
    assert shown == [("snapshot-1", False)]


def test_run_menu_compares_stored_snapshots_with_its_footprint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QIVOT_HOME", str(tmp_path))
    repository = SqliteRunRepository(tmp_path / "qci.db")
    run = make_run()
    repository.save(run)
    repository.close()

    class Snapshots:
        def list_snapshots(self, backend_name: str | None = None) -> list[SnapshotListItem]:
            assert backend_name == "stub_backend"
            return [
                SnapshotListItem(
                    snapshot_id=f"snapshot-{index}",
                    provider="stub",
                    backend_name="stub_backend",
                    source=SnapshotSource.LIVE_CALIBRATION,
                    calibrated_at=run.created_at,
                    first_captured_at=run.created_at,
                    last_captured_at=run.created_at,
                    capture_count=1,
                )
                for index in (1, 2)
            ]

        def close(self) -> None:
            pass

    monkeypatch.setattr(cli, "_snapshot_repository", lambda **_: Snapshots())
    compared: list[tuple[Any, ...]] = []
    monkeypatch.setattr(cli, "snapshot_compare", lambda *args: compared.append(args))
    actions: list[interactive.Action] = []
    monkeypatch.setattr(interactive, "run_interactive", lambda value: actions.extend(value))
    cli.interactive_hub()
    keys = iter(
        ["ENTER", "DOWN", "DOWN", "DOWN", "ENTER", "ENTER", "ENTER", "ENTER", "BACKSPACE", "q"]
    )
    ui = interactive.InteractiveUI(key_reader=lambda: next(keys), writer=lambda _: None, height=24)

    actions[1].handler(ui)

    assert len(compared) == 1
    assert {compared[0][0], compared[0][1]} == {"snapshot-1", "snapshot-2"}
    assert compared[0][2:] == (run.run_id, False, False)


def test_run_action_requires_confirmation_before_invoking_cli(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actions: list[interactive.Action] = []
    monkeypatch.setattr(interactive, "run_interactive", lambda value: actions.extend(value))
    called: list[tuple[Any, ...]] = []
    monkeypatch.setattr(cli, "run", lambda *args: called.append(args))
    cli.interactive_hub()
    keys = _typed("examples/bell.py")
    keys = iter(
        [
            *keys,
            "ENTER",
            "ENTER",
            "ENTER",
            "ENTER",
            "ENTER",
            "ENTER",
            "ENTER",
            "ENTER",
            "ENTER",
        ]
    )
    ui = interactive.InteractiveUI(key_reader=lambda: next(keys), writer=lambda _: None, height=24)

    actions[0].handler(ui)

    assert called == []


def test_command_hub_actions_call_existing_cli_workflows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actions: list[interactive.Action] = []
    monkeypatch.setattr(interactive, "run_interactive", lambda value: actions.extend(value))
    cli.interactive_hub()
    calls: dict[str, list[tuple[Any, ...]]] = {}

    def record(name: str) -> Any:
        return lambda *args: calls.setdefault(name, []).append(args)

    for name in (
        "run",
        "snapshot_capture",
    ):
        monkeypatch.setattr(cli, name, record(name))

    class EmptyRepository:
        def list_runs(self) -> list[Any]:
            return []

        def get(self, _: str) -> Any:
            raise AssertionError("empty browser should not fetch a record")

        def close(self) -> None:
            pass

    class EmptySnapshots:
        def list_snapshots(self, backend_name: str | None = None) -> list[SnapshotListItem]:
            return []

        def close(self) -> None:
            pass

    monkeypatch.setattr(cli, "_repository", lambda **_: EmptyRepository())
    monkeypatch.setattr(cli, "_snapshot_repository", lambda **_: EmptySnapshots())
    comparison = object()

    def get_comparison(*args: Any) -> object:
        calls.setdefault("compare", []).append(args)
        return comparison

    monkeypatch.setattr(
        cli,
        "_comparison_result",
        get_comparison,
    )
    monkeypatch.setattr(interactive.InteractiveUI, "show_comparison", lambda *_: None)
    handlers = {action.label: action.handler for action in actions}

    def invoke(label: str, answers: Sequence[str | None]) -> None:
        ui = interactive.InteractiveUI(
            key_reader=lambda: next(_key_stream), writer=lambda _: None, height=12
        )
        _key_stream = _answers(answers)
        handlers[label](ui)

    invoke("Run workload", ["workload.py", None, None, None, None, None, None, None, None, "y"])
    invoke("Runs", [None])
    invoke("Compare runs", ["base", "candidate", None])
    invoke("Snapshots", [None])
    invoke("Capture snapshot", ["ibm_fez", None, "y"])

    assert calls["run"][0][0] == Path("workload.py")
    assert calls["run"][0][1:] == ("fake_sherbrooke", None, None, None, 1000, 2, "build", [])
    assert calls["compare"] == [("base", "candidate", [])]
    assert calls["snapshot_capture"] == [("ibm_fez", DEFAULT_ACCOUNT)]


def test_snapshot_browser_keeps_record_export_and_comparison_actions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actions: list[interactive.Action] = []
    monkeypatch.setattr(interactive, "run_interactive", lambda value: actions.extend(value))
    cli.interactive_hub()
    calls: dict[str, list[tuple[Any, ...]]] = {}

    def record(name: str) -> Any:
        return lambda *args: calls.setdefault(name, []).append(args)

    for name in ("snapshot_show", "snapshot_export", "snapshot_compare", "snapshot_compare_run"):
        monkeypatch.setattr(cli, name, record(name))

    class EmptyRepository:
        def list_runs(self) -> list[Any]:
            return []

        def close(self) -> None:
            pass

    class EmptySnapshots:
        def list_snapshots(self, backend_name: str | None = None) -> list[SnapshotListItem]:
            return []

        def close(self) -> None:
            pass

    monkeypatch.setattr(cli, "_repository", lambda **_: EmptyRepository())
    monkeypatch.setattr(cli, "_snapshot_repository", lambda **_: EmptySnapshots())
    answers = iter(
        ["snapshot-id", "fixture.json", DEFAULT_ACCOUNT, "candidate", "run-id", "run-id"]
    )
    ui = interactive.InteractiveUI(key_reader=lambda: "BACKSPACE", writer=lambda _: None)
    monkeypatch.setattr(ui, "prompt", lambda _label, _default=None: next(answers))
    monkeypatch.setattr(ui, "confirm", lambda _message: True)
    monkeypatch.setattr(ui, "execute", lambda _title, callback: callback())
    record_actions: list[interactive.Action] = []
    monkeypatch.setattr(ui, "menu", lambda _title, items: record_actions.extend(items))

    actions[3].handler(ui)
    assert [action.label for action in record_actions] == [
        "View record",
        "View JSON",
        "Export fixture",
        "Compare with snapshot",
        "Compare with run",
        "Calibration ages",
    ]
    for action in record_actions:
        action.handler(ui)

    assert calls["snapshot_show"] == [("snapshot-id", False), ("snapshot-id", True)]
    assert calls["snapshot_export"] == [("snapshot-id", Path("fixture.json"), DEFAULT_ACCOUNT)]
    assert calls["snapshot_compare"] == [("snapshot-id", "candidate", "run-id", True, True)]
    assert calls["snapshot_compare_run"] == [("run-id", "snapshot-id", True)]


def test_browse_noninteractive_exits_without_creating_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = tmp_path / "store"
    monkeypatch.setenv("QIVOT_HOME", str(store))

    result = CliRunner().invoke(cli.app, ["browse"])

    assert result.exit_code == 1
    assert "needs an interactive terminal" in result.stdout
    assert not store.exists()
