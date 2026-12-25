"""Keyboard driven terminal browser for persisted run records."""

import importlib
import os
import select
import sys
import textwrap
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager

KeyReader = Callable[[], str]
ScreenWriter = Callable[[str], None]


def read_key() -> str:
    """Read one key from an interactive Windows or POSIX terminal."""
    if sys.platform == "win32":
        import msvcrt

        key = msvcrt.getwch()
        if key in ("\x00", "\xe0"):
            return {
                "H": "UP",
                "P": "DOWN",
                "I": "PGUP",
                "Q": "PGDN",
            }.get(msvcrt.getwch(), "")
        if key == "\x1b":
            return "ESC"
        if key == "\x08":
            return "BACKSPACE"
        if key in ("\r", "\n"):
            return "ENTER"
        return key

    descriptor = sys.stdin.fileno()
    with terminal_keys():
        while True:
            key = _read_posix_key(descriptor)
            if key:
                return key


_ESCAPE_WAIT = 0.05
"""Seconds to wait for the rest of an escape sequence before treating ESC as a key."""

_SEQUENCES = {
    "[A": "UP",
    "[B": "DOWN",
    "OA": "UP",
    "OB": "DOWN",
    "[5~": "PGUP",
    "[6~": "PGDN",
}

_active_descriptors: set[int] = set()


@contextmanager
def terminal_keys() -> Iterator[None]:
    """Keep a POSIX terminal unbuffered and silent until the block exits, then restore it.

    Input that is already waiting is kept: the mode changes apply immediately and never flush.
    Nested use, and use without an interactive POSIX terminal, change nothing.
    """
    if sys.platform == "win32":
        yield
        return
    try:
        descriptor = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        yield
        return
    if descriptor in _active_descriptors or not os.isatty(descriptor):
        yield
        return
    termios = importlib.import_module("termios")
    previous = termios.tcgetattr(descriptor)
    current = termios.tcgetattr(descriptor)
    current[3] &= ~(termios.ICANON | termios.ECHO)
    current[6] = list(current[6])
    current[6][termios.VMIN] = 1
    current[6][termios.VTIME] = 0
    termios.tcsetattr(descriptor, termios.TCSANOW, current)
    _active_descriptors.add(descriptor)
    try:
        yield
    finally:
        _active_descriptors.discard(descriptor)
        termios.tcsetattr(descriptor, termios.TCSANOW, previous)


def _read_byte(descriptor: int, timeout: float | None = None) -> bytes:
    """Read one byte; empty when the timeout passes first. Raises EOFError on closed input."""
    if timeout is not None and not select.select([descriptor], [], [], timeout)[0]:
        return b""
    try:
        data = os.read(descriptor, 1)
    except OSError as exc:
        raise EOFError from exc
    if not data:
        raise EOFError
    return data


def _read_posix_key(descriptor: int) -> str:
    """Decode one key from raw terminal bytes; an empty string means an ignored sequence."""
    first = _read_byte(descriptor)
    if first == b"\x1b":
        introducer = _read_byte(descriptor, _ESCAPE_WAIT)
        if not introducer:
            return "ESC"
        if introducer not in (b"[", b"O"):
            return ""
        sequence = introducer.decode()
        while len(sequence) < 16:
            byte = _read_byte(descriptor, _ESCAPE_WAIT)
            if not byte:
                return ""
            sequence += byte.decode("latin-1")
            if 0x40 <= byte[0] <= 0x7E and (introducer == b"O" or byte != b"["):
                return _SEQUENCES.get(sequence, "")
        return ""
    if first in (b"\x7f", b"\x08"):
        return "BACKSPACE"
    if first in (b"\r", b"\n"):
        return "ENTER"
    lead = first[0]
    length = 2 if 0xC0 <= lead < 0xE0 else 3 if 0xE0 <= lead < 0xF0 else 4 if lead >= 0xF0 else 1
    raw = first
    while len(raw) < length:
        byte = _read_byte(descriptor, _ESCAPE_WAIT)
        if not byte:
            break
        raw += byte
    return raw.decode("utf-8", errors="ignore")


def panel_body_rows(height: int) -> int:
    """Return the content rows available in a compact terminal panel."""
    panel_height = min(max(8, int(height * 0.72)), max(5, height))
    return max(1, min(8, panel_height - 4))


class InlinePanel:
    """Redraw one bounded panel below the shell's existing output."""

    def __init__(
        self,
        writer: ScreenWriter,
        *,
        height: int,
        width: int,
        max_width: int = 88,
        fill_height: bool = False,
    ) -> None:
        self.writer = writer
        self.height = height
        self.width = width
        self.max_width = max_width
        self.fill_height = fill_height
        self.rows = 0

    def draw(
        self,
        title: str,
        lines: Sequence[str],
        footer: str,
        *,
        highlights: Sequence[bool] | None = None,
        highlight_spans: Sequence[Sequence[tuple[int, int, str]]] | None = None,
    ) -> None:
        panel_width = min(max(8, self.width - 2), self.max_width)
        inner_width = max(1, panel_width - 4)
        wrapped: list[str] = []
        wrapped_highlights: list[bool] = []
        wrapped_spans: list[list[tuple[int, int, str]]] = []
        for index, line in enumerate(lines):
            parts = textwrap.wrap(
                line,
                width=inner_width,
                drop_whitespace=False,
                replace_whitespace=False,
                break_long_words=True,
                break_on_hyphens=False,
            ) or [""]
            wrapped.extend(parts)
            wrapped_highlights.extend([bool(highlights and highlights[index])] * len(parts))
            if highlight_spans is None:
                wrapped_spans.extend([] for _ in parts)
            else:
                position = 0
                for part in parts:
                    part_spans = []
                    for start, end, side in highlight_spans[index]:
                        overlap_start = max(start, position)
                        overlap_end = min(end, position + len(part))
                        if overlap_start < overlap_end:
                            part_spans.append(
                                (overlap_start - position, overlap_end - position, side)
                            )
                    wrapped_spans.append(part_spans)
                    position += len(part)
        title_text = f" {title} "
        top = "╭" + title_text + "─" * max(0, panel_width - len(title_text) - 2) + "╮"
        if len(top) > panel_width:
            top = "╭" + "─" * (panel_width - 2) + "╮"
        horizontal = "─" * (panel_width - 2)
        content = [top]
        for line, highlighted, spans in zip(
            wrapped, wrapped_highlights, wrapped_spans, strict=True
        ):
            body = f"│ {line:<{inner_width}} │"
            if spans:
                painted = []
                position = 0
                for start, end, side in sorted(spans):
                    painted.append(body[position : start + 2])
                    color = "44" if side == "baseline" else "45"
                    painted.append(f"\x1b[{color};97m{body[start + 2 : end + 2]}\x1b[0m")
                    position = end + 2
                painted.append(body[position:])
                body = "".join(painted)
            elif highlighted:
                baseline, separator, candidate = body.partition(" │ ")
                body = (
                    f"\x1b[1;34m{baseline}\x1b[0m{separator}\x1b[1;35m{candidate}\x1b[0m"
                    if separator
                    else f"\x1b[1;36m{body}\x1b[0m"
                )
            content.append(body)
        if self.fill_height:
            footer_rows = len(textwrap.wrap(footer, inner_width) or [""])
            blank_rows = max(0, self.height - len(content) - footer_rows - 2)
            content.extend(f"│ {'':<{inner_width}} │" for _ in range(blank_rows))
        content.append(f"├{horizontal}┤")
        content.extend(
            f"│ {line:<{inner_width}} │" for line in (textwrap.wrap(footer, inner_width) or [""])
        )
        content.append("╰" + horizontal + "╯")
        content = content[: max(5, self.height)]
        left = max(0, (self.width - panel_width) // 2)
        if self.rows:
            self.writer(f"\x1b[{self.rows}A\r\x1b[J")
        self.writer("\n".join(" " * left + line for line in content) + "\n")
        self.rows = len(content)
