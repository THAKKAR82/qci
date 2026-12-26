"""Inline keyboard menu shared by the interactive Qivot commands."""

import sys
import textwrap
from collections.abc import Callable, Sequence
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from io import StringIO
from shutil import get_terminal_size
from typing import TextIO

import typer

from qivot.cli.browser import (
    InlinePanel,
    KeyReader,
    ScreenWriter,
    panel_body_rows,
    read_key,
    terminal_keys,
)
from qivot.cli.compare_view import comparison_rows, difference_spans
from qivot.domain.comparison import Comparison

ActionHandler = Callable[["InteractiveUI"], None]


@dataclass(frozen=True)
class Action:
    label: str
    description: str
    handler: ActionHandler


class InteractiveUI:
    """Menu, prompt, and in-place output views for terminal command workflows."""

    def __init__(
        self,
        *,
        key_reader: KeyReader = read_key,
        writer: ScreenWriter | None = None,
        height: int | None = None,
        width: int | None = None,
    ) -> None:
        self.key_reader = key_reader
        terminal = sys.stdout
        self.writer = writer or (lambda value: self._write_terminal(terminal, value))
        terminal_size = get_terminal_size((80, 24))
        self.height = height or terminal_size.lines
        self.width = width or terminal_size.columns
        self.panel = InlinePanel(self.writer, height=self.height, width=self.width)

    @staticmethod
    def _write_terminal(stream: TextIO, value: str) -> None:
        stream.write(value)
        stream.flush()

    def _draw(self, title: str, lines: Sequence[str], footer: str) -> None:
        self.panel.draw(title, lines, footer)

    def prompt(self, label: str, default: str | None = None) -> str | None:
        """Read one editable line. Enter on an empty line returns the default, or an empty
        string without one; Esc returns None, so a caller can tell cancelling from Enter."""
        value = ""
        while True:
            default_hint = f" [{default}]" if default is not None else ""
            shown_value = value[-max(1, self.width - 8) :]
            if len(shown_value) < len(value):
                shown_value = "…" + shown_value[1:]
            self._draw(
                "Qivot input",
                [f"{label}{default_hint}", f"> {shown_value}_"],
                "Enter accepts • Backspace edits",
            )
            key = self.key_reader()
            if key == "ENTER":
                return value or (default if default is not None else "")
            if key == "ESC":
                return None
            if key == "BACKSPACE":
                value = value[:-1]
            elif len(key) == 1 and key.isprintable():
                value += key

    def confirm(self, message: str) -> bool:
        answer = self.prompt(f"{message} (y to confirm)", "n")
        return (answer or "").strip().lower() in {"y", "yes"}

    def _full_panel(self) -> InlinePanel:
        """A panel that fills the alternate screen, used by the expanded views."""
        return InlinePanel(
            self.writer,
            height=max(5, self.height - 1),
            width=self.width,
            max_width=max(8, self.width - 2),
            fill_height=True,
        )

    @staticmethod
    def _wrap_output(raw_lines: Sequence[str], width: int) -> tuple[list[str], list[int]]:
        """Wrap output lines to ``width``; also return each row's source line index."""
        rows: list[str] = []
        sources: list[int] = []
        for index, line in enumerate(raw_lines):
            parts = textwrap.wrap(
                line,
                width=width,
                drop_whitespace=False,
                replace_whitespace=False,
            ) or [""]
            rows.extend(parts)
            sources.extend([index] * len(parts))
        return rows, sources

    def show_output(self, title: str, output: str) -> None:
        """Scroll captured output in the compact panel. Output that does not fit can be
        expanded to the full terminal with f, and shrunk again with f; Backspace returns from
        either view, as in the comparison view. The text itself is never changed."""
        raw_lines = output.splitlines() or ["(No output)"]
        compact_width = max(10, min(84, self.width - 6))
        compact_lines, compact_sources = self._wrap_output(raw_lines, compact_width)
        compact_page = max(1, panel_body_rows(self.height))
        expandable = len(compact_lines) > compact_page
        full_panel = self._full_panel()
        full_width = max(10, min(max(8, self.width - 2), full_panel.max_width) - 4)
        full_lines, full_sources = self._wrap_output(raw_lines, full_width)
        expanded = False
        offset = 0
        try:
            while True:
                lines = full_lines if expanded else compact_lines
                if expanded:
                    help_text = "↑/↓ PgUp/PgDn scroll • f shrinks • Backspace returns"
                    footer_rows = len(
                        textwrap.wrap(f"9999-9999/9999  {help_text}", full_width) or [""]
                    )
                    page_size = max(1, full_panel.height - footer_rows - 3)
                elif expandable:
                    help_text = "↑/↓ PgUp/PgDn scroll • f expands • Backspace returns"
                    page_size = compact_page
                else:
                    help_text = "↑/↓ PgUp/PgDn scroll • Backspace returns"
                    page_size = compact_page
                offset = min(max(0, offset), max(0, len(lines) - page_size))
                visible = lines[offset : offset + page_size]
                footer = (
                    f"{offset + 1}-{min(offset + page_size, len(lines))}/{len(lines)}  {help_text}"
                )
                (full_panel if expanded else self.panel).draw(title, visible, footer)
                key = self.key_reader()
                if key in ("BACKSPACE", "q", "Q", "ESC"):
                    return
                if key in ("f", "F") and expandable:
                    source = (full_sources if expanded else compact_sources)[offset]
                    expanded = not expanded
                    self.writer("\x1b[?1049h\x1b[H" if expanded else "\x1b[?1049l")
                    full_panel.rows = 0
                    offset = (full_sources if expanded else compact_sources).index(source)
                    continue
                delta = {
                    "UP": -1,
                    "DOWN": 1,
                    "PGUP": -page_size,
                    "PGDN": page_size,
                }.get(key)
                if delta is not None:
                    offset = min(max(0, offset + delta), max(0, len(lines) - page_size))
        finally:
            if expanded:
                self.writer("\x1b[?1049l")

    def show_comparison(self, comparison: Comparison) -> None:
        """Browse semantic comparison rows in compact or alternate-screen mode."""
        rows = comparison_rows(comparison)
        expanded = False
        offset = 0
        full_panel = self._full_panel()
        try:
            while True:
                panel = full_panel if expanded else self.panel
                panel_width = min(max(8, self.width - 2), panel.max_width)
                lines, spans = difference_spans(
                    rows,
                    panel_width - 4,
                    comparison.baseline_run_id,
                    comparison.candidate_run_id,
                )
                footer_help = (
                    "* changed row; changed text: blue baseline, magenta candidate  "
                    "↑/↓ PgUp/PgDn  f expand/shrink  Backspace return"
                )
                footer_rows = len(textwrap.wrap(f"9999-9999/9999  {footer_help}", panel_width - 4))
                page_size = (
                    max(1, full_panel.height - footer_rows - 3)
                    if expanded
                    else max(1, panel_body_rows(self.height))
                )
                offset = min(offset, max(0, len(lines) - page_size))
                footer = (
                    f"{offset + 1}-{min(offset + page_size, len(lines))}/{len(lines)}  "
                    f"{footer_help}"
                )
                panel.draw(
                    "Run comparison · baseline → candidate",
                    lines[offset : offset + page_size],
                    footer,
                    highlight_spans=spans[offset : offset + page_size],
                )
                key = self.key_reader()
                if key in ("BACKSPACE", "q", "Q", "ESC"):
                    return
                if key in ("f", "F"):
                    expanded = not expanded
                    self.writer("\x1b[?1049h\x1b[H" if expanded else "\x1b[?1049l")
                    full_panel.rows = 0
                    continue
                delta = {"UP": -1, "DOWN": 1, "PGUP": -page_size, "PGDN": page_size}.get(key)
                if delta is not None:
                    offset = min(max(0, offset + delta), max(0, len(lines) - page_size))
        finally:
            if expanded:
                self.writer("\x1b[?1049l")

    def execute(self, title: str, callback: Callable[[], None]) -> None:
        """Capture a direct CLI command's output and display it inside the inline UI."""
        captured = StringIO()
        self._draw(title, ["Working…"], "Please wait")
        try:
            with redirect_stdout(captured), redirect_stderr(captured):
                callback()
        except typer.Exit as exc:
            if not captured.getvalue():
                captured.write(f"Command exited with status {exc.exit_code}.\n")
        except Exception as exc:
            captured.write(f"error: {type(exc).__name__}: {exc}\n")
        self.show_output(title, captured.getvalue())

    def menu(self, title: str, actions: Sequence[Action], *, submenu: bool = True) -> None:
        """Choose and run actions until q or Esc, or Backspace in a submenu."""
        if not actions:
            return
        selected = 0
        offset = 0
        page_size = max(1, panel_body_rows(self.height) - 2)
        while True:
            visible = actions[offset : offset + page_size]
            lines: list[str] = []
            for index, action in enumerate(visible, start=offset):
                marker = ">" if index == selected else " "
                lines.append(f"{marker} {action.label}")
            selected_action = actions[selected]
            leave = "Backspace returns" if submenu else "q exit"
            footer = (
                f"{selected + 1}/{len(actions)}  {selected_action.description}  "
                f"Up/Down select | Enter open | {leave}"
            )
            self._draw(title, lines, footer)

            key = self.key_reader()
            if key in ("q", "Q", "ESC") or (submenu and key == "BACKSPACE"):
                return
            if key in ("UP", "DOWN", "PGUP", "PGDN"):
                delta = {"UP": -1, "DOWN": 1, "PGUP": -page_size, "PGDN": page_size}[key]
                selected = min(max(0, selected + delta), len(actions) - 1)
                if selected < offset:
                    offset = selected
                elif selected >= offset + page_size:
                    offset = selected - page_size + 1
            elif key == "ENTER":
                try:
                    actions[selected].handler(self)
                except Exception as exc:
                    self.show_output("Command error", f"error: {type(exc).__name__}: {exc}")

    def pick(
        self, title: str, choices: Sequence[tuple[str, str, str]], *, note: str | None = None
    ) -> str | None:
        """Select a stored record; each choice is (ID, label, description). A note, when
        given, stays above the choices."""
        if not choices:
            self.show_output(title, "No records are available.")
            return None
        selected = 0
        offset = 0
        page_size = max(1, panel_body_rows(self.height) - (2 if note else 1))
        while True:
            visible = choices[offset : offset + page_size]
            lines = ([note] if note else []) + [
                f"{'>' if offset + index == selected else ' '} {label}"
                for index, (_, label, _) in enumerate(visible)
            ]
            self._draw(
                title,
                lines,
                f"{selected + 1}/{len(choices)}  {choices[selected][2]}  "
                "Up/Down select | Enter open | Backspace returns",
            )
            key = self.key_reader()
            if key in ("BACKSPACE", "q", "Q", "ESC"):
                return None
            if key == "ENTER":
                return choices[selected][0]
            if key in ("UP", "DOWN", "PGUP", "PGDN"):
                delta = {"UP": -1, "DOWN": 1, "PGUP": -page_size, "PGDN": page_size}[key]
                selected = min(max(0, selected + delta), len(choices) - 1)
                if selected < offset:
                    offset = selected
                elif selected >= offset + page_size:
                    offset = selected - page_size + 1


def run_interactive(
    actions: Sequence[Action],
    *,
    start_action: str | None = None,
    key_reader: KeyReader = read_key,
    writer: ScreenWriter | None = None,
    height: int | None = None,
) -> None:
    """Run the command hub below the shell output, redrawing one panel in place.

    Ctrl-C and closed input end the session quietly; the cursor, the main screen and the
    terminal settings are restored first.
    """
    ui = InteractiveUI(key_reader=key_reader, writer=writer, height=height)
    if start_action is not None and all(item.label != start_action for item in actions):
        raise ValueError(f"unknown interactive action: {start_action}")
    with terminal_keys() if key_reader is read_key else nullcontext():
        ui.writer("\x1b[?25l\n")
        try:
            if start_action is None:
                ui.menu("Qivot command hub", actions, submenu=False)
            else:
                next(item for item in actions if item.label == start_action).handler(ui)
        except (KeyboardInterrupt, EOFError):
            pass
        finally:
            ui.writer("\x1b[?25h\n")
