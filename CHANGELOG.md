# Changelog

All notable changes to this project are documented in this file. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow the rules in
ADR 0009, section 8: before 1.0, a minor version for any change to the command surface, an
exit code, a JSON shape or a store schema, and a patch version otherwise.
`ComparisonPolicy.version`, `ENGINE_VERSION` and the store schema versions are independent of
the package version; an entry names any of them that change.

## [Unreleased]

### Added

- `qivot check FILE [--as-of TIME] [--json] [--verbose]` (M2a, ADR 0013): evaluates the
  conditions written in a version-controlled TOML file (`schema = "qivot.checks.1"`, read with
  `tomllib`) against stored records, and reports for each check "condition met", "condition
  not met" or "could not be evaluated". This version evaluates two kinds on a stored run's
  fixed footprint: `calibration_value` (any reported value strictly above or below the
  user's limit, in the unit the file states, never converted) and `calibration_age` (any
  value dated strictly more than `older_than_hours` before as of). The snapshot is the
  device's snapshot with the newest live capture at or before as of; historical lookups are
  never used, and a capture older than `snapshot_max_age_hours` (or `"no_limit"`) makes the
  check not evaluated, while one exactly that old is used. A known value beyond the limit
  gives "met"; "not met" needs a usable value for every matching resource; nothing matched
  is never "not met". New exit codes, used by this command only: 3 (a condition met) and 4
  (none met, one or more not evaluated); 0, 2 (invalid file, every error naming the check and
  the key) and 1 (damaged store) keep their meaning. The first three lines of the text, and
  the JSON `summary`, give the count and names of each outcome. Every evaluated check prints
  the hardware it watches (the footprint run, its backend and the qubits of each matching
  resource) and, whatever the outcome, the largest value (`any_above`), the smallest
  (`any_below`) or the oldest age with every resource holding it. Read-only, offline, works
  without the `ibm` extra, never stored, and sends no notification. `kind = "observable"` is
  refused with exit 2 until M2c. New identifiers: file schema `qivot.checks.1`, policy
  `qivot.check.v1`, methods `qivot.check.calibration_value` and
  `qivot.check.calibration_age` (version 1). `ComparisonPolicy.version`, `ENGINE_VERSION`,
  every existing method identifier, every golden file and both store schemas are unchanged.

## [0.2.0] - 2026-12-26

Calibration ages of a run's footprint, pre-flight, and the interactive terminal. Comparison
rules, record schemas and JSON output are unchanged.

### Added

- `qivot snapshot ages SNAPSHOT --footprint-run RUN [--as-of TIME] [--json] [--verbose]`
  (M1.6b, ADR 0011): for each calibration value of a stored run's footprint in a stored
  snapshot, two calculated ages, at the snapshot's first live capture and as of a stated time
  (default now, to the second; `--as-of` needs an explicit offset, exit 2 otherwise), with the
  oldest and median per parameter and the oldest overall. Values that are not physical
  measurements are listed as excluded (`NON_MEASUREMENT_PARAMETERS` in the IBM adapter). A
  run on a fake is accepted only against its listed device, with every footprint resource
  checked in the device's configuration. Read-only, offline, never stored. New method
  identifier `qivot.footprint_ages.1`; `ComparisonPolicy.version`, `ENGINE_VERSION`, every
  existing method identifier and both store schemas are unchanged.
- Stored re-measurement intervals in `qivot snapshot ages` (M1.6c, ADR 0011 section 3 and
  amendment e): per footprint value, the distinct provider dates across the stored snapshots
  of the device up to the as-of time, and, with at least 4 dates, the minimum, median and
  maximum interval between them, each labeled as an upper bound on the provider's interval.
  The summary adds one column with the range of each group's median intervals; `--verbose`
  lists every series. `history_coverage` gives the snapshots read, their earliest and latest
  `calibrated_at`, median and largest gap, and `history_snapshot_set`. `--history-days N`
  (a positive whole number) limits the history to snapshots calibrated in the N days before
  the as-of time; `history_window` is always shown. A new read method reads no raw payload
  and adds no table, column or index. `age_report_id` is unchanged. The default text wraps
  every line outside the table at 100 columns and, without `--history-days`, adds a line that
  names it, since snapshots stored at uneven spacing can lengthen the intervals; that line is
  shown only when the table shows at least one stored interval (M1.6d, amendment f).
- Pre-flight in `qivot snapshot ages` (M1.6d, ADR 0011 section 7 and amendment f):
  `--workload PATH` with `--entrypoint`, `--seed`, `--seed-transpiler` and
  `--optimization-level` (the defaults of `qivot run`) compiles the workload once, offline,
  against a transpiler target built from the snapshot's stored configuration and properties,
  and reports the ages for the footprint it chose. Nothing is executed or stored. Needs the
  `ibm` extra (exit 2 without it); a workload that does not load exits 2, a compilation that
  cannot be done exits 1. Without a transpiler seed Qivot chooses one, prints it and records
  it. The target is built with fixed options (`include_control_flow=True`,
  `include_fractional_gates=False`, `filter_faulty=True`), without the provider's translation
  stage plugin `ibm_dynamic_circuits`, which the report states. A circuit with control flow
  gets the footprint's `unsupported_dynamic` status, and a snapshot without configuration the
  status `unavailable`. `from_jsonable` decodes stored payloads. New method identifier
  `qivot.footprint_ages.preflight.1`; the JSON of `--footprint-run` reports is unchanged.
- An interactive terminal (PR #10, by dhruvhptl, an addition approved by the user): `qivot`
  without arguments and `qivot browse` open a keyboard-driven command hub to run a workload,
  browse runs and snapshots, compare runs and snapshots, capture a snapshot and export a
  fixture, through the existing commands. In a terminal, `qivot compare` without selectors
  opens the run picker. The comparison screen shows baseline and candidate side by side,
  marks changed rows with `*` and changed text in blue (baseline) and magenta (candidate),
  shows every limitation and the evidence kind of every metric, and summarizes sets of more
  than 10 entries. Ctrl-C and closed input end the session with the terminal restored.
  `qivot browse` outside a terminal prints a note and exits 1. Direct command output, JSON,
  goldens, `ComparisonPolicy.version`, `ENGINE_VERSION`, comparison IDs and both store
  schemas are unchanged.
- "Calibration ages" in the interactive hub (M1.6d-hub), on the main menu and in the menu of
  a chosen snapshot: `qivot snapshot ages` for a stored run or for a new circuit (a workload
  file, with optional transpiler seed, optimization level and entrypoint), then the as-of time
  and the history days, with the command's defaults on Enter. The hub calls the existing
  command and shows its default text; output, JSON and exit codes are unchanged. The snapshot
  picker labels each snapshot live or historical lookup with its device and calibration date,
  newest first, and for a new circuit leaves out and counts historical lookups, which hold no
  configuration to build a target from. It reads list columns only, never a raw payload
  (`SnapshotListItem` gains `source`, read from the existing column; no schema change).
  Before a workload file is run, the hub says that it runs the file's Python code on this
  computer and that nothing is sent to IBM, and asks to confirm. Esc cancels at every prompt
  (`InteractiveUI.prompt` returns an empty string, not None, for Enter on an empty line).
- In the interactive hub, command output that does not fit in the panel can be expanded to
  the full terminal with `f`, as the comparison screen can, and shrunk again with `f`;
  Backspace returns from either view, and the main screen is restored on every exit,
  Ctrl-C included. The output text is unchanged; only its wrapping follows the panel width.

### Changed

- In the interactive hub, an action that needs the `ibm` extra ("Run workload", "Capture
  snapshot", "Export fixture", and "A new circuit" under "Calibration ages") shows the extra's
  install message as soon as it is chosen, before any prompt, when the extra is missing. "Run
  workload" suggests `fake_fez` as the backend (before, `fake_sherbrooke`), so its run can be
  used with `qivot snapshot ages` and `qivot snapshot compare-run`; `qivot run --help` and the
  message for an unknown backend name `fake_fez` too.
- Version 0.2.0. Release 0.1.0 stays frozen at commit `d7fe531` and the two files recorded
  for it, which were published on TestPyPI only; the first PyPI release will be 0.2.0 or
  later (ADR 0009, section 8, clarifications of 2026-12-25 and 2026-12-26).

### Fixed

- A workload that calls `sys.exit()` at import or inside its entrypoint is now a workload load
  error, reported as `workload PATH:ENTRYPOINT called sys.exit(CODE) while loading`. Before,
  `qivot run` on such a file printed nothing, recorded nothing and exited 0 (or exited with
  the workload's own code), and the interactive hub closed. Now `qivot run` and `qivot snapshot
  ages --workload` exit 2 like other load errors, nothing is recorded, and the hub shows the
  message and stays open. Ctrl-C is not caught and still stops Qivot.

## [0.1.0] - 2026-12-24

Release 1 (R1, ADR 0009): packaging and first-run usability. Comparison rules, record schemas
and JSON output are unchanged.

### Added

- Distribution `qivot` (import package and command `qivot`), version 0.1.0, under the Apache
  License 2.0, with `LICENSE`, `NOTICE` and `AUTHORS`. The package is typed (`py.typed`).
- An `ibm` extra for the provider SDKs (`qiskit`, `qiskit-ibm-runtime` below 0.51,
  `qiskit-aer`). Without it, `qivot run`, `qivot snapshot capture`, `qivot snapshot backfill` and
  `qivot snapshot export` exit 2 with the install command; every other command works.
- `qivot where`: the path of the `qci.db` file that commands use.
- `qivot doctor`: local, read-only checks of Python, the package, its dependencies, the `ibm`
  extra, the saved IBM account (by name only) and the store. Exit 1 when a check reports a
  problem.
- Selectors: every run or snapshot argument accepts a full ID, a unique ID prefix of 8 or
  more characters, or `[BACKEND:]latest[~N]` (`BACKEND:` required for snapshots, which are
  ordered by `calibrated_at`). Ambiguity exits 1 with the candidates listed.
- A summary printed first by `qivot compare`, `qivot snapshot compare` and
  `qivot snapshot compare-run`, with per-parameter calibration magnitudes (median and largest
  absolute and relative deltas, labeled calculated). `--verbose` adds the previous full text.
- `CONTRIBUTING.md`, with the Developer Certificate of Origin 1.1 for contributions.

### Changed

- The default store is per user (`~/Library/Application Support/qivot` on macOS,
  `%LOCALAPPDATA%\qivot` on Windows, `$XDG_DATA_HOME/qivot` or `~/.local/share/qivot` elsewhere),
  no longer `./.qci` in the current directory. `QIVOT_HOME` overrides it. An existing
  `./.qci/qci.db` is never moved; commands print a note with the `QIVOT_HOME` setting that keeps
  using it.
- The default text output of the three comparison commands is the summary; use `--verbose`
  for the full text. `--json` output is unchanged.
- An argument shorter than 8 characters that is not a stored ID is now a usage error (exit 2)
  instead of an unknown ID (exit 1).
- Run and snapshot records keep the version of the `qivot` distribution under the package
  key `qci`.
- Renamed to Qivot (ADR 0010): the distribution, the command and the import package are
  `qivot`, the store variable is `QIVOT_HOME` (`QCI_HOME` is honored when `QIVOT_HOME` is
  unset; when both are set and differ, `QIVOT_HOME` wins and `qivot where` says so), the
  per-user directory is `qivot`, and the base exception is `QivotError`. A store in the R1b
  per-user `qci` directory gets the same note as `./.qci`. Stored and hashed identifiers are
  unchanged: the `qci.db` file name, the `qci` package key, `qci_version`, and every
  `qci.compare.*`, `qci.snapshot.*` and `qci.summary.*` method and version string, so existing
  stores open unchanged and comparison IDs are the same.

Unchanged: `ComparisonPolicy.version` (`qci.compare.v3`), the comparison engine version
(`qci.compare.engine.4`), the run and snapshot record schemas (version 1), and the store
schemas (run 1, snapshot 2).
