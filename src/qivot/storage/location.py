"""Where the store lives (ADR 0009, section 3; ADR 0010). Standard library only.

``QIVOT_HOME`` names the directory holding ``qci.db``; ``QCI_HOME``, its name before the rename
to Qivot, is honored when ``QIVOT_HOME`` is unset. An empty value counts as unset. Otherwise
the store is per user, in the platform's data directory. Stores from earlier versions, a
``./.qci/qci.db`` from before R1 and the R1b per-user ``qci`` directory, are never moved,
copied, linked or merged: callers only report them.
"""

import os
import shlex
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

DB_FILENAME = "qci.db"
"""Unchanged by the rename to Qivot, so existing stores keep working (ADR 0010)."""
HOME_VARIABLE = "QIVOT_HOME"
FALLBACK_HOME_VARIABLE = "QCI_HOME"
DATA_DIRECTORY = "qivot"
R1B_DATA_DIRECTORY = "qci"
"""The per-user directory name of R1b, before the rename."""
LEGACY_DIRECTORY = ".qci"
"""The project-local store directory of versions before R1."""


def user_data_directory(
    platform: str, environ: Mapping[str, str], home: Path, name: str = DATA_DIRECTORY
) -> Path:
    """The per-user store directory for ``platform`` (a ``sys.platform`` value)."""
    if platform == "darwin":
        return home / "Library" / "Application Support" / name
    if platform == "win32":
        local = environ.get("LOCALAPPDATA")
        return Path(local) / name if local else home / "AppData" / "Local" / name
    xdg = environ.get("XDG_DATA_HOME")
    if xdg and Path(xdg).is_absolute():
        return Path(xdg) / name
    return home / ".local" / "share" / name


@dataclass(frozen=True)
class StoreLocation:
    directory: Path
    """Absolute."""
    source: Literal["QIVOT_HOME", "QCI_HOME", "per-user default"]
    ignored_qci_home: str | None = None
    """``QCI_HOME``'s value when it is set and names another directory than ``QIVOT_HOME``,
    which wins."""

    @property
    def db(self) -> Path:
        return self.directory / DB_FILENAME


def _home_variables_set(environ: Mapping[str, str]) -> bool:
    return bool(environ.get(HOME_VARIABLE) or environ.get(FALLBACK_HOME_VARIABLE))


def store_location(
    platform: str | None = None,
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> StoreLocation:
    environ = os.environ if environ is None else environ
    qivot_home = environ.get(HOME_VARIABLE)
    qci_home = environ.get(FALLBACK_HOME_VARIABLE)
    if qivot_home:
        directory = Path(qivot_home).absolute()
        ignored = qci_home if qci_home and Path(qci_home).absolute() != directory else None
        return StoreLocation(directory, "QIVOT_HOME", ignored)
    if qci_home:
        return StoreLocation(Path(qci_home).absolute(), "QCI_HOME")
    directory = user_data_directory(
        sys.platform if platform is None else platform, environ, home or Path.home()
    )
    return StoreLocation(directory.absolute(), "per-user default")


def legacy_stores(
    cwd: Path,
    platform: str | None = None,
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> list[Path]:
    """Directories, absolute, of stores from earlier versions, when neither ``QIVOT_HOME`` nor
    ``QCI_HOME`` is set: ``cwd/.qci`` (before R1) and the R1b per-user ``qci`` directory, each
    only when its ``qci.db`` is a file.

    Only ``cwd`` is checked, never its parents, and only with ``Path.is_file``.
    """
    environ = os.environ if environ is None else environ
    if _home_variables_set(environ):
        return []
    candidates = [
        cwd.absolute() / LEGACY_DIRECTORY,
        user_data_directory(
            sys.platform if platform is None else platform,
            environ,
            home or Path.home(),
            R1B_DATA_DIRECTORY,
        ).absolute(),
    ]
    return [d for d in candidates if (d / DB_FILENAME).is_file()]


def shell_quoted(path: Path) -> str:
    """``path`` quoted for a POSIX shell: in double quotes when nothing in it expands there
    (``$``, a backtick, ``"``, ``\\`` or ``!``), otherwise with ``shlex.quote``, so that a pasted
    command never runs part of a directory name."""
    text = str(path)
    if not set(text) & set('$`"\\!'):
        return f'"{text}"'
    return shlex.quote(text)


def legacy_note(legacies: list[Path], location: StoreLocation) -> str:
    one = len(legacies) == 1
    lines = [
        f"note: Qivot now uses {location.db} by default, but "
        + (
            "a store from an earlier version exists:"
            if one
            else "stores from earlier versions exist:"
        ),
        *(f"  {directory / DB_FILENAME}" for directory in legacies),
        f"To keep using {'it' if one else 'one of them'}, set {HOME_VARIABLE} to its directory:",
        *(f"  export {HOME_VARIABLE}={shell_quoted(directory)}" for directory in legacies),
    ]
    return "\n".join(lines)


def create_store_directory(directory: Path) -> None:
    """Create ``directory`` for a write, mode 0o700 on POSIX. An existing one is untouched."""
    directory.parent.mkdir(parents=True, exist_ok=True)
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError:
        return
    if os.name == "posix":
        directory.chmod(0o700)  # mkdir's mode is reduced by the umask
