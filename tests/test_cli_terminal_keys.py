"""Real keyboard bytes through a pseudo-terminal into the interactive menu (POSIX only).

Each test starts a child Python process whose stdin, stdout and stderr are the slave side of a
pseudo-terminal, which is also its controlling terminal, so Ctrl-C raises SIGINT as it does in a
user's shell. The test writes raw bytes to the master side, the way a terminal emulator does.
"""

import json
import os
import select
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX pseudo-terminals only")

SRC = Path(__file__).resolve().parents[1] / "src"

CHILD = r"""
import signal

# A suite started in the background (``pytest &``) runs with SIGINT ignored, and a child
# inherits that, so Ctrl-C would do nothing. Restore Python's default SIGINT handling first.
signal.signal(signal.SIGINT, signal.default_int_handler)

import fcntl
import json
import sys
import termios

fcntl.ioctl(0, termios.TIOCSCTTY, 0)

from qivot.cli.interactive import Action, run_interactive

mode, out = sys.argv[1], sys.argv[2]
before = termios.tcgetattr(0)
result = {"chosen": [], "typed": None}


def choose(index):
    return lambda ui: result["chosen"].append(index)


def type_text(ui):
    result["typed"] = ui.prompt("Text")


def long_output(ui):
    ui.show_output("Result", "\n".join(f"line-{index:02d}" for index in range(40)))
    result["chosen"].append("output closed")


if mode == "menu":
    actions = [Action(f"item {index}", f"action {index}", choose(index)) for index in range(4)]
elif mode == "output":
    actions = [Action("output", "long output", long_output)]
else:
    actions = [Action("type", "type text", type_text)]

sys.stdout.write("READY\n")
sys.stdout.flush()
try:
    run_interactive(actions, height=24)
finally:
    after = termios.tcgetattr(0)
    # BSD kernels set the PENDIN status bit whenever canonical mode is switched back on.
    before[3] &= ~termios.PENDIN
    after[3] &= ~termios.PENDIN
    result["restored"] = after == before
    with open(out, "w") as handle:
        json.dump(result, handle)
"""


def _drive(
    tmp_path: Path, mode: str, chunks: Sequence[bytes], *, pause: float = 0.3
) -> tuple[dict[str, Any], int, bytes]:
    """Run the child, write each chunk after a pause, and drain its output throughout."""
    pty = pytest.importorskip("pty")
    master, slave = pty.openpty()
    out = tmp_path / "result.json"
    env = {**os.environ, "PYTHONPATH": str(SRC), "TERM": "xterm-256color"}
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, mode, str(out)],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env=env,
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

    try:
        start = time.monotonic()
        while b"READY" not in screen and time.monotonic() - start < 30:
            drain(0.05)
        assert b"READY" in screen, screen.decode(errors="replace")
        for chunk in chunks:
            drain(pause)
            if child.poll() is not None:
                break
            os.write(master, chunk)
        deadline = time.monotonic() + 10
        while child.poll() is None and time.monotonic() < deadline:
            drain(0.05)
        drain(0.1)
    finally:
        if child.poll() is None:
            child.kill()
        child.wait()
        os.close(master)
    result: dict[str, Any] = json.loads(out.read_text()) if out.exists() else {}
    return result, child.returncode, bytes(screen)


def test_down_arrow_moves_the_selection(tmp_path: Path) -> None:
    result, code, screen = _drive(tmp_path, "menu", [b"\x1b[B", b"\r", b"q"])
    assert result["chosen"] == [1], screen.decode(errors="replace")
    assert code == 0
    assert result["restored"] is True


def test_application_mode_arrows_are_understood(tmp_path: Path) -> None:
    result, _, screen = _drive(tmp_path, "menu", [b"\x1bOB", b"\x1bOB", b"\x1bOA", b"\r", b"q"])
    assert result["chosen"] == [1], screen.decode(errors="replace")


def test_two_quick_down_arrows_both_register(tmp_path: Path) -> None:
    result, _, screen = _drive(tmp_path, "menu", [b"\x1b[B\x1b[B\r", b"q"])
    assert result["chosen"] == [2], screen.decode(errors="replace")


def test_unknown_sequences_are_ignored(tmp_path: Path) -> None:
    result, _, screen = _drive(tmp_path, "menu", [b"\x1b[C\x1b[1;5D\x1b[B\r", b"q"])
    assert result["chosen"] == [1], screen.decode(errors="replace")


def test_escape_exits_the_menu(tmp_path: Path) -> None:
    result, code, screen = _drive(tmp_path, "menu", [b"\x1b"])
    assert code == 0, screen.decode(errors="replace")
    assert result["chosen"] == []
    assert result["restored"] is True
    assert screen.rstrip().endswith(b"\x1b[?25h")


def test_pasted_text_arrives_complete(tmp_path: Path) -> None:
    result, _, screen = _drive(tmp_path, "prompt", [b"\r", "héllo wörld ✓\r".encode(), b"q"])
    assert result["typed"] == "héllo wörld ✓", screen.decode(errors="replace")
    assert result["restored"] is True


def test_ctrl_c_exits_without_a_traceback_and_restores_the_terminal(tmp_path: Path) -> None:
    result, code, screen = _drive(tmp_path, "menu", [b"\x1b[B", b"\x03"])
    assert code == 0, screen.decode(errors="replace")
    assert b"Traceback" not in screen
    assert b"KeyboardInterrupt" not in screen
    assert screen.rstrip().endswith(b"\x1b[?25h")
    assert result["restored"] is True


def _between(screen: bytes, start: bytes, end: bytes) -> bytes:
    begin = screen.index(start) + len(start)
    return screen[begin : screen.index(end, begin)]


def test_long_output_expands_with_f_and_shrinks_with_f(tmp_path: Path) -> None:
    result, code, screen = _drive(tmp_path, "output", [b"\r", b"f", b"f", b"\x7f", b"q"])
    text = screen.decode(errors="replace")
    assert code == 0, text
    assert result["chosen"] == ["output closed"], text
    assert result["restored"] is True
    compact = _between(screen, b"READY", b"\x1b[?1049h")
    expanded = _between(screen, b"\x1b[?1049h", b"\x1b[?1049l")
    assert b"f expands" in compact and b"line-15" not in compact, text
    assert b"f shrinks" in expanded and b"line-15" in expanded, text
    after = screen[screen.index(b"\x1b[?1049l") :]
    assert b"f expands" in after, text
    assert screen.count(b"\x1b[?1049h") == screen.count(b"\x1b[?1049l") == 1
    assert screen.rstrip().endswith(b"\x1b[?25h")


def test_backspace_returns_from_the_expanded_output(tmp_path: Path) -> None:
    result, code, screen = _drive(tmp_path, "output", [b"\r", b"f", b"\x7f", b"q"])
    text = screen.decode(errors="replace")
    assert code == 0, text
    assert result["chosen"] == ["output closed"], text
    assert result["restored"] is True
    assert screen.count(b"\x1b[?1049h") == screen.count(b"\x1b[?1049l") == 1
    after = screen[screen.index(b"\x1b[?1049l") :]
    assert b"long output" in after, text
    assert screen.rstrip().endswith(b"\x1b[?25h")


def test_ctrl_c_in_the_expanded_output_restores_the_main_screen(tmp_path: Path) -> None:
    result, code, screen = _drive(tmp_path, "output", [b"\r", b"f", b"\x03"])
    text = screen.decode(errors="replace")
    assert code == 0, text
    assert b"Traceback" not in screen
    assert result["restored"] is True
    assert screen.count(b"\x1b[?1049h") == screen.count(b"\x1b[?1049l") == 1
    assert screen.rstrip().endswith(b"\x1b[?25h")


def test_closed_input_ends_the_key_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    from qivot.cli.browser import read_key

    with Path(os.devnull).open() as closed:
        monkeypatch.setattr(sys, "stdin", closed)
        with pytest.raises(EOFError):
            read_key()


def test_closed_input_exits_the_hub_and_restores_the_cursor() -> None:
    from qivot.cli.interactive import Action, run_interactive

    def closed() -> str:
        raise EOFError

    screens: list[str] = []
    run_interactive(
        [Action("item", "action", lambda ui: None)],
        key_reader=closed,
        writer=screens.append,
        height=24,
    )
    assert screens[-1] == "\x1b[?25h\n"
