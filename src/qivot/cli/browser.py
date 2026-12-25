"""Keyboard driven terminal browser for persisted run records."""

import importlib
import select
import sys
import textwrap
from collections.abc import Callable, Sequence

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

    tty = importlib.import_module("tty")
    termios = importlib.import_module("termios")
    stream = sys.stdin
    descriptor = stream.fileno()
    previous = termios.tcgetattr(descriptor)
    try:
        tty.setcbreak(descriptor)
        current = termios.tcgetattr(descriptor)
        current[3] &= ~termios.ECHO
        termios.tcsetattr(descriptor, termios.TCSANOW, current)
        key = stream.read(1)
        if key == "\x1b":
            if select.select([stream], [], [], 0.05)[0]:
                sequence = stream.read(2)
                if sequence in ("[5", "[6"):
                    sequence += stream.read(1)
                return {
                    "[A": "UP",
                    "[B": "DOWN",
                    "[5~": "PGUP",
                    "[6~": "PGDN",
                }.get(sequence, "ESC")
            return "ESC"
        if key in ("\x7f", "\x08"):
            return "BACKSPACE"
        if key in ("\r", "\n"):
            return "ENTER"
        return key
    finally:
        termios.tcsetattr(descriptor, termios.TCSADRAIN, previous)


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
                    color = "41" if side == "baseline" else "42"
                    painted.append(f"\x1b[{color};97m{body[start + 2 : end + 2]}\x1b[0m")
                    position = end + 2
                painted.append(body[position:])
                body = "".join(painted)
            elif highlighted:
                baseline, separator, candidate = body.partition(" │ ")
                body = (
                    f"\x1b[1;31m{baseline}\x1b[0m{separator}\x1b[1;32m{candidate}\x1b[0m"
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
