"""Per-user store, ``qivot where`` and the note about stores from earlier versions (ADR 0009,
section 3; ADR 0010)."""

import os
import stat
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import make_run
from qivot.cli.app import app
from qivot.storage.location import (
    StoreLocation,
    legacy_note,
    legacy_stores,
    store_location,
    user_data_directory,
)
from qivot.storage.sqlite import SqliteRunRepository

HOME = Path("/home/someone")
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("platform", "environ", "expected"),
    [
        ("darwin", {}, HOME / "Library" / "Application Support" / "qivot"),
        ("win32", {"LOCALAPPDATA": "/data/local"}, Path("/data/local") / "qivot"),
        ("win32", {}, HOME / "AppData" / "Local" / "qivot"),
        ("win32", {"LOCALAPPDATA": ""}, HOME / "AppData" / "Local" / "qivot"),
        ("linux", {"XDG_DATA_HOME": "/xdg/data"}, Path("/xdg/data") / "qivot"),
        ("linux", {"XDG_DATA_HOME": "relative/data"}, HOME / ".local" / "share" / "qivot"),
        ("linux", {}, HOME / ".local" / "share" / "qivot"),
        ("freebsd14", {}, HOME / ".local" / "share" / "qivot"),
    ],
    ids=[
        "darwin",
        "win32-localappdata",
        "win32-no-localappdata",
        "win32-empty-localappdata",
        "other-xdg-absolute",
        "other-xdg-relative",
        "other-xdg-unset",
        "freebsd",
    ],
)
def test_per_user_directory(platform: str, environ: dict[str, str], expected: Path) -> None:
    assert user_data_directory(platform, environ, HOME) == expected
    location = store_location(platform, environ, HOME)
    assert location == StoreLocation(expected.absolute(), "per-user default")
    assert location.db == expected.absolute() / "qci.db"


def test_qivot_home_overrides_and_empty_counts_as_unset(tmp_path: Path) -> None:
    for platform in ("darwin", "win32", "linux"):
        chosen = store_location(platform, {"QIVOT_HOME": str(tmp_path)}, HOME)
        assert chosen == StoreLocation(tmp_path, "QIVOT_HOME")
        empty = store_location(platform, {"QIVOT_HOME": ""}, HOME)
        assert empty.source == "per-user default"


def test_qci_home_is_honored_as_a_fallback(tmp_path: Path) -> None:
    for environ in ({"QCI_HOME": str(tmp_path)}, {"QIVOT_HOME": "", "QCI_HOME": str(tmp_path)}):
        assert store_location("linux", environ, HOME) == StoreLocation(tmp_path, "QCI_HOME")
    assert store_location("linux", {"QCI_HOME": ""}, HOME).source == "per-user default"


def test_qivot_home_wins_over_a_different_qci_home(tmp_path: Path) -> None:
    qivot, qci = tmp_path / "qivot", tmp_path / "qci"
    both = store_location("linux", {"QIVOT_HOME": str(qivot), "QCI_HOME": str(qci)}, HOME)
    assert both == StoreLocation(qivot, "QIVOT_HOME", ignored_qci_home=str(qci))
    same = store_location("linux", {"QIVOT_HOME": str(qivot), "QCI_HOME": str(qivot)}, HOME)
    assert same == StoreLocation(qivot, "QIVOT_HOME", ignored_qci_home=None)


def test_relative_home_variables_are_made_absolute(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    assert store_location("linux", {"QIVOT_HOME": "rel"}, HOME).directory == tmp_path / "rel"
    assert store_location("linux", {"QCI_HOME": "old"}, HOME).directory == tmp_path / "old"


def _default_db() -> Path:
    return store_location().db


READ_ONLY = [
    ["runs"],
    ["show", "01ARZ3NDEKTSV4RRFFQ69G5FAV"],
    ["compare", "01ARZ3NDEKTSV4RRFFQ69G5FAV", "01ARZ3NDEKTSV4RRFFQ69G5FAW"],
    ["snapshots"],
    ["snapshot", "show", "01ARZ3NDEKTSV4RRFFQ69G5FAV"],
    ["where"],
    ["doctor"],
]


@pytest.mark.parametrize("args", READ_ONLY, ids=" ".join)
def test_read_only_commands_on_a_missing_per_user_store_create_nothing(
    args: list[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("qivot.adapters.qiskit_ibm.live.saved_account_names", lambda: None)
    home = Path(os.environ["HOME"])
    result = CliRunner().invoke(app, args)
    assert result.exit_code in (0, 1), result.output
    assert list(home.iterdir()) == []
    assert list(tmp_path.iterdir()) == []
    if args == ["runs"]:
        assert result.stdout == "No runs recorded yet.\n"
    if args == ["snapshots"]:
        assert result.stdout == "No snapshots recorded yet.\n"


def test_first_write_creates_the_per_user_directory_with_mode_0o700(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    directory = _default_db().parent
    assert not directory.parent.exists()
    result = CliRunner().invoke(
        app,
        ["run", str(ROOT / "examples" / "bell.py"), "--backend", "fake_sherbrooke", "--seed", "7"],
    )
    assert result.exit_code == 0, result.output
    assert (directory / "qci.db").is_file()
    if os.name == "posix":
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    listed = CliRunner().invoke(app, ["runs"])
    assert result.stdout.strip() in listed.stdout


def test_an_existing_directory_keeps_its_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = tmp_path / "store"
    store.mkdir(mode=0o755)
    store.chmod(0o755)
    monkeypatch.setenv("QIVOT_HOME", str(store))
    result = CliRunner().invoke(app, ["run", str(tmp_path / "missing.py"), "--backend", "fake_fez"])
    assert result.exit_code == 2
    assert stat.S_IMODE(store.stat().st_mode) == 0o755


# --- qivot where ---------------------------------------------------------------------------------


def test_where_prints_the_default_path_and_opens_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["where"])
    assert result.exit_code == 0
    assert result.stdout == f"{_default_db()}\n"
    assert Path(result.stdout.strip()).is_absolute()
    assert result.stderr == (
        "source: per-user default\n"
        "file: does not exist yet (the first command that writes creates it)\n"
    )
    assert not _default_db().parent.exists()


def test_where_with_qivot_home_and_an_existing_damaged_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "qci.db").write_bytes(b"not a database")
    monkeypatch.setenv("QIVOT_HOME", str(tmp_path))
    result = CliRunner().invoke(app, ["where"])
    assert result.exit_code == 0
    assert result.stdout == f"{tmp_path / 'qci.db'}\n"
    assert result.stderr == "source: QIVOT_HOME\nfile: exists\n"
    assert (tmp_path / "qci.db").read_bytes() == b"not a database"


def test_where_with_qci_home_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("QCI_HOME", str(tmp_path))
    result = CliRunner().invoke(app, ["where"])
    assert result.exit_code == 0
    assert result.stdout == f"{tmp_path / 'qci.db'}\n"
    assert result.stderr.startswith("source: QCI_HOME\n")


def test_where_says_a_different_qci_home_is_ignored(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    qivot, qci = tmp_path / "qivot", tmp_path / "qci"
    monkeypatch.setenv("QIVOT_HOME", str(qivot))
    monkeypatch.setenv("QCI_HOME", str(qci))
    result = CliRunner().invoke(app, ["where"])
    assert result.exit_code == 0
    assert result.stdout == f"{qivot / 'qci.db'}\n"
    assert result.stderr == (
        "source: QIVOT_HOME\n"
        f"note: QCI_HOME ({qci}) is ignored: QIVOT_HOME is set and takes precedence\n"
        "file: does not exist yet (the first command that writes creates it)\n"
    )
    monkeypatch.setenv("QCI_HOME", str(qivot))
    assert "is ignored" not in CliRunner().invoke(app, ["where"]).stderr


# --- the note about stores from earlier versions -----------------------------------------------

RUN_ID = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
NOTED = [
    ["runs"],
    ["show", RUN_ID],
    ["compare", RUN_ID, RUN_ID],
    ["snapshots"],
    ["snapshot", "show", RUN_ID],
    ["snapshot", "compare", RUN_ID, RUN_ID, "--footprint-run", RUN_ID],
    ["snapshot", "compare-run", RUN_ID, RUN_ID],
    ["snapshot", "export", RUN_ID, "--fixture", "out.json"],
    ["snapshot", "capture", "--backend", "ibm_fez"],
    ["snapshot", "backfill", "--backend", "ibm_fez", "--days", "1"],
    ["run", "missing.py", "--backend", "fake_fez"],
    ["where"],
    ["doctor"],
]


def _store_with_one_run(directory: Path) -> Path:
    directory.mkdir(parents=True)
    repository = SqliteRunRepository(directory / "qci.db")
    repository.save(make_run(RUN_ID))
    repository.close()
    return directory


def _r1b_directory() -> Path:
    """The R1b per-user directory under the test's HOME."""
    return user_data_directory(sys.platform, os.environ, Path.home(), "qci").absolute()


@pytest.fixture
def legacy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A ./.qci/qci.db with one run, in a working directory of its own."""
    work = tmp_path / "work"
    _store_with_one_run(work / ".qci")
    monkeypatch.setattr("qivot.adapters.qiskit_ibm.live.saved_account_names", lambda: None)
    return work


def _expected_note(*directories: Path) -> str:
    return legacy_note(list(directories), store_location()) + "\n"


def test_note_text_for_one_store(legacy: Path) -> None:
    assert _expected_note(legacy / ".qci") == (
        f"note: Qivot now uses {_default_db()} by default, but a store from an earlier version "
        "exists:\n"
        f"  {legacy / '.qci' / 'qci.db'}\n"
        "To keep using it, set QIVOT_HOME to its directory:\n"
        f'  export QIVOT_HOME="{legacy / ".qci"}"\n'
    )


def test_note_names_both_stores(legacy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r1b = _store_with_one_run(_r1b_directory())
    monkeypatch.chdir(legacy)
    assert legacy_stores(legacy) == [legacy / ".qci", r1b]
    result = CliRunner().invoke(app, ["runs"])
    assert result.exit_code == 0
    assert result.stderr == (
        f"note: Qivot now uses {_default_db()} by default, but stores from earlier versions "
        "exist:\n"
        f"  {legacy / '.qci' / 'qci.db'}\n"
        f"  {r1b / 'qci.db'}\n"
        "To keep using one of them, set QIVOT_HOME to its directory:\n"
        f'  export QIVOT_HOME="{legacy / ".qci"}"\n'
        f'  export QIVOT_HOME="{r1b}"\n'
    )
    doctor = CliRunner().invoke(app, ["doctor"])
    notes = [x for x in doctor.stdout.splitlines() if x.startswith("note     legacy store: ")]
    assert notes == [
        f"note     legacy store: {d / 'qci.db'} is from an earlier version and neither "
        "QIVOT_HOME nor QCI_HOME is set: runs healthy, schema version 1, 1 runs; snapshots empty"
        for d in (legacy / ".qci", r1b)
    ]


def test_note_for_the_r1b_per_user_directory_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r1b = _store_with_one_run(_r1b_directory())
    before = (r1b / "qci.db").read_bytes()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("qivot.adapters.qiskit_ibm.live.saved_account_names", lambda: None)
    result = CliRunner().invoke(app, ["runs"])
    assert result.stderr == _expected_note(r1b)
    assert result.stdout == "No runs recorded yet.\n"  # the R1b store is reported, never read
    assert (r1b / "qci.db").read_bytes() == before
    assert not (store_location().directory).exists()


@pytest.mark.parametrize("args", NOTED, ids=" ".join)
def test_every_command_prints_the_note_and_changes_nothing_else(
    legacy: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    db = legacy / ".qci" / "qci.db"
    before = (db.read_bytes(), db.stat().st_mtime_ns)
    plain = tmp_path / "plain"
    plain.mkdir()

    monkeypatch.chdir(plain)
    without = CliRunner().invoke(app, args)
    monkeypatch.chdir(legacy)
    with_note = CliRunner().invoke(app, args)

    assert with_note.stderr.startswith(_expected_note(legacy / ".qci"))
    assert with_note.stderr.count("note: Qivot now uses") == 1
    assert "note: Qivot now uses" not in without.stderr
    assert with_note.exit_code == without.exit_code
    if args == ["doctor"]:
        # doctor reports the legacy store as one of its checks, on stdout (section 4).
        (extra,) = [x for x in with_note.stdout.splitlines() if x not in without.stdout]
        assert extra.startswith(f"note     legacy store: {db} is from an earlier version")
        assert with_note.stdout.replace(extra + "\n", "") == without.stdout
    else:
        assert with_note.stdout == without.stdout
    assert (db.read_bytes(), db.stat().st_mtime_ns) == before


@pytest.mark.parametrize("variable", ["QIVOT_HOME", "QCI_HOME"])
def test_no_note_when_a_home_variable_is_set(
    legacy: Path, monkeypatch: pytest.MonkeyPatch, variable: str
) -> None:
    _store_with_one_run(_r1b_directory())
    monkeypatch.chdir(legacy)
    monkeypatch.setenv(variable, str(legacy / ".qci"))
    result = CliRunner().invoke(app, ["runs"])
    assert result.exit_code == 0
    assert result.stderr == ""
    assert RUN_ID in result.stdout


def test_no_note_from_a_subdirectory(legacy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    child = legacy / "child"
    child.mkdir()
    monkeypatch.chdir(child)
    assert legacy_stores(child) == []
    assert CliRunner().invoke(app, ["runs"]).stderr == ""


def test_no_note_for_a_directory_named_qci_db(tmp_path: Path) -> None:
    (tmp_path / ".qci" / "qci.db").mkdir(parents=True)
    assert legacy_stores(tmp_path, environ={}, home=tmp_path) == []
    assert legacy_stores(tmp_path, environ={"QIVOT_HOME": "", "QCI_HOME": ""}, home=tmp_path) == []


@pytest.mark.parametrize(
    ("directory", "quoted"),
    [
        ("/Users/a b/work/.qci", '"/Users/a b/work/.qci"'),
        ("/tmp/$(touch x)/.qci", "'/tmp/$(touch x)/.qci'"),
        ("/tmp/`id`/.qci", "'/tmp/`id`/.qci'"),
        ('/tmp/a"b/.qci', """'/tmp/a"b/.qci'"""),
        ("/tmp/it's/.qci", '"/tmp/it\'s/.qci"'),
        ("/tmp/a\\b!/.qci", "'/tmp/a\\b!/.qci'"),
    ],
)
def test_the_export_line_never_expands_the_directory_name(directory: str, quoted: str) -> None:
    note = legacy_note([Path(directory)], StoreLocation(Path("/s"), "per-user default"))
    assert note.endswith(f"  export QIVOT_HOME={quoted}")
