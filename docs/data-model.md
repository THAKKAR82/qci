# Data model

This document describes the **M0** run record. It also marks which concepts are deliberately
deferred and which questions are still open.

## Principles

- **Immutable.** A Run is written once. Corrections are new records, never edits.
- **Normalized plus raw.** Qivot keeps the fields it understands *and* the provider's raw
  payload. Nothing is dropped because the normalized model ignores it.
- **Versioned.** Every record carries `schema_version`. Readers upcast older versions with
  explicit, tested functions.
- **Epistemically labeled.** Every metric states how it was obtained.
- **No speculative fields.** Fields are added when a real requirement exists, with an explicit
  migration. Tags are the exception because they are useful immediately.

## M0 Run record

All models are Pydantic v2 with `frozen=True` and `extra="forbid"`. Timestamps are UTC and
timezone-aware.

```
Run
├── run_id: str                      time-sortable, random (ULID-style)
├── schema_version: int = 1
├── qci_version: str
├── created_at: datetime
├── status: succeeded | failed
├── error: RunError | None           stage (resolve_backend|snapshot|compile|execute|metrics),
│                                    error_type (qualified), message (sanitized, truncated)
├── tags: dict[str, str]
├── workload: WorkloadSource
│     source_path, source_sha256, entrypoint, name
├── provenance
│     git: GitProvenance             commit, branch, dirty, remote (credentials stripped); all nullable
│     environment: EnvironmentProvenance
│                                    python_version, python_implementation, platform,
│                                    packages{name: version | None}, config_hash
│                                    (key "qci": the qivot distribution, R1)
├── logical_circuit: CircuitSummary  (always present: load failures are not recorded)
├── compilation: CompilationRecord | None
│     compiler{name, version}, config: CompileConfig, config_hash,
│     output: CircuitSummary, layout (initial/final index layout, nullable), duration_ms
├── backend: Backend | None
│     provider, name, version, num_qubits, is_simulator
├── backend_snapshot: BackendSnapshot | None
│     source: live_calibration | static_fake | simulator_ideal
│     captured_at, calibrated_at (nullable), basis_gates, coupling_edges,
│     provider_raw: {properties: JSON, configuration: JSON}   (verbatim)
├── execution: ExecutionRecord | None
│     config: ExecutionConfig        shots, seed_simulator           (what was requested)
│     primitive, config_hash, started_at, finished_at, provider_job_id (what actually ran)
├── result: ExecutionResult | None
│     counts: dict[creg_name, dict[bitstring, int]], total_shots, provider_metadata: JSON
└── metrics: list[Metric]
      name, value, unit, kind: EvidenceKind, method, method_version, uncertainty (nullable)

CircuitSummary
  num_qubits, num_clbits, depth, size, op_counts (sorted), two_qubit_gate_count,
  two_qubit_edges (sorted list of qubit pairs), qasm3 (nullable), qasm3_error (nullable),
  exporter{name, version}
```

Fields after `logical_circuit` are nullable so that a failed run can keep everything captured
before the failure. A succeeded run must have all of them, which the model validates.

`CompileConfig` holds `optimization_level` and `seed_transpiler`. `ExecutionConfig` holds only
what was requested. The primitive that actually ran is recorded on `ExecutionRecord`.

For a transpiled circuit, `num_qubits` is the whole device, 127 for `fake_sherbrooke`. The
qubits actually used are visible through `layout` and `two_qubit_edges`, which use physical
indices. Logical-circuit edges use virtual indices.

### Raw payload encoding

Provider payloads are converted to JSON losslessly. Types JSON cannot represent are tagged:

| Python value | Stored as |
|---|---|
| `datetime` | `{"$datetime": "<ISO-8601 with offset>"}` |
| `complex` | `{"$complex": [real, imag]}` |
| non-finite float | `{"$float": "nan" \| "inf" \| "-inf"}` |
| tuple | list |

Any other non-JSON type raises an error and is never stringified or dropped. A Bell run on
`fake_sherbrooke` produces a record of about 560 KB, dominated by raw calibration data. This
motivates the M0.5 move to deduplicated blobs.

### Backend snapshot semantics

`captured_at` is when Qivot read the data. `calibrated_at` is when the provider says the
calibration was taken. For fake backends these differ greatly. `FakeSherbrooke` reports a
calibration date of 2025-02-26, frozen in the package. That is why `source=static_fake` is
explicit. A static fake snapshot must never be mistaken for live hardware state.

### EvidenceKind

| Kind | Meaning | First used |
|---|---|---|
| `measured` | Directly observed: counts, shots, timings | M0 |
| `calculated` | Deterministically derived from measured or recorded data: depth, gate counts, later fidelity against an ideal | M0 |
| `heuristic` | A rule of thumb without statistical guarantees | later |
| `statistical` | An estimate with stated uncertainty from a named test or estimator | M1 |
| `model_prediction` | The output of a learned or analytical predictive model | later |
| `causal_claim` | A claim that X caused Y, which requires explicit evidence and method | later |

## Identity and hashing (provisional)

**Circuit and workload identity is an unresolved research and architecture question.** M0
deliberately defines no canonical circuit ID or workload ID.

Why it is hard:
- OpenQASM 3 text is deterministic for a fixed Qiskit version, but the exporter can change
  between releases. It also encodes incidental choices such as register names and gate
  definitions.
- QPY is a faithful archival format, but its binary format is versioned per release (format
  17 in Qiskit 2.5), so its bytes are unstable across versions.
- The same logical intent can be expressed by different circuits. Whether two circuits that
  are equivalent up to qubit relabeling are "the same workload" depends on the question asked.
- Parameterized circuits and sweeps complicate identity further.

M0 therefore preserves the *inputs* to any future identity scheme:
- the workload source file SHA-256 and entrypoint
- OpenQASM 3 text for the logical and transpiled circuits, with exporter name and version
- the structural summary: counts, depth, op counts and two-qubit edges
- QPY archival, added in M0.5

M0 also computes **convenience hashes**: SHA-256 over canonical JSON for `CompileConfig`,
`ExecutionConfig` and the environment. These help spot "same config?" quickly. They are
explicitly *not* identities, and their canonicalization may change with a schema version.

Canonical JSON means sorted keys, UTF-8, no insignificant whitespace, and no NaN or Infinity.

**Run identity** is not content-based. A run is an event, so `run_id` is random and
time-sortable.

## Schema evolution

- `schema_version` starts at 1.
- A breaking change bumps the version and adds an upcast function from the previous version.
  Stored records are never rewritten.
- The first planned bump is M0.5, which moves `provider_raw` and QASM text to content-addressed
  blobs referenced by `ContentRef`.

## M1.3 calibration snapshots (insert-only, separate from runs)

A calibration snapshot is not a run. It is the calibration a provider published for a backend,
read by `qivot snapshot capture`, and stored insert-only beside the runs table. The design is
in [ADR 0005](adr/0005-live-calibration-snapshots.md). Models live in
`qivot/domain/snapshot.py`.

- **`CalibrationSnapshot`** (`schema_version` 1): `snapshot_id`, `content_hash`, `provider`,
  `backend_name`, `backend_version`, `source` (`live_calibration` for captures,
  `historical_lookup` for backfilled documents),
  `captured_at`, `calibrated_at`, `capture_options`, `extraction_method` and its version,
  `redactions`, `environment` and `provider_raw` (`{"properties", "configuration"}`). It has no
  git provenance, host, user path, account name, token or instance.
- **`SnapshotCapture`**: one row per successful capture. Capturing identical content again
  adds only a capture row, so the capture log is the history. `method` is `live_capture`
  (`qivot snapshot capture`, the default) or `historical_lookup` (`qivot snapshot backfill`,
  M1.5c), and `requested_before` is set exactly for a lookup: the requested time, in UTC with
  a zero offset. See "Historical lookups" below.
- **`Measurement`**: the generic projection of a snapshot, one row per reported (resource,
  parameter), in extraction order with duplicates kept. `resource_kind` and `resource` are
  adapter-defined and opaque to core, so a neutral-atom site or a logical patch needs no
  schema change (ADR 0006). The IBM adapter writes `qubit/<i>`, `gate/<name>/<q0,q1>` and
  `general`.

Semantics:

- **`captured_at`** is when Qivot first read this content. **`calibrated_at`** is the provider's
  document-level timestamp, for IBM the properties' top-level `last_update_date`, converted
  to UTC. It is neither the newest nor the oldest parameter date: on `ibm_fez`, some parameters
  carry later dates and many carry earlier ones. Per-parameter dates are kept as
  `Measurement.measured_at`.
- **Unavailable is null, never 0.** A reported value that cannot be represented (non-finite,
  complex or redacted) has `value=None`. An unreported parameter has no row.
- **Content hash:** `sha256` over canonical JSON of `{provider, backend_name,
  capture_options, provider_raw}`, after redaction and UTC normalization. It excludes
  `captured_at` and the environment, so it does not depend on the capturing machine's
  timezone.
- **Redaction:** credential-like values are replaced with `{"$redacted": "<rule>"}` and their
  JSON paths are listed in `redactions`. The values are never kept. This is the one exception
  to "keep raw data".
- **Fixtures:** `qivot snapshot export` writes a `SnapshotFixture`: `fixture_format`,
  `fixture_origin` (`live_capture` or `synthetic`), `fixture_note`, the snapshot with
  placeholder IDs, its measurements and its captures. Historical lookup data is never
  exported.

### Historical lookups (M1.5c)

`qivot snapshot backfill` stores calibration a provider published for a real device at an
earlier time, returned by a lookup for a requested time
([ADR 0008](adr/0008-historical-backfill.md)).

- **Snapshot:** `source = historical_lookup` records how Qivot first obtained the content.
  `captured_at` is when Qivot made the first request that returned it, not a calibration time;
  `calibrated_at` is the returned document's `last_update_date`. `backend_version` comes from
  the properties document. `provider_raw` is `{"properties": ..., "configuration": null}`:
  the provider keeps no configuration history, and the current configuration is never paired
  with an older document.
- **Capture:** `method = historical_lookup` and `requested_before`. The store keeps each
  lookup in `snapshot_lookups` with `method_version` (`qci.snapshot.backfill.1`).
  `requested_before` is never in `capture_options`, so the content hash formula is unchanged
  and two requested times returning one document give one snapshot and two lookup captures.
- **Validation:** a lookup is stored only if the returned `last_update_date` is present and
  at or before `requested_before`.
- **Stamp time.** Backfilled history is documents by provider stamp time, not what a user
  would have seen at a given time: a document stamped before a requested time can have been
  published after it. This was observed on `ibm_fez` (publication lag of at least 5 min 33 s,
  ADR 0008 Findings). Documents published and superseded between two grid times are not
  recovered.
- **Local only.** Backfilled data stays in the user's local store. It is never committed to
  the repository or redistributed (ADR 0008 section 6, D29).

### Snapshot comparison (M1.3c)

`SnapshotComparison` (`qivot/domain/snapshot.py`, method version `qci.compare.snapshot.1`) is
directional, baseline to candidate, and never persisted. It holds both `SnapshotSide`s (ID,
provider, backend, content hash, source, `captured_at`, `calibrated_at`), the elapsed time
between captures as a `calculated` metric, the footprint run ID and backend, whether a
footprint backend mismatch was allowed, the footprint, and a `HardwareComparison`.

- `snapshot_comparison_id` is deterministic: a hash of both snapshot IDs, the footprint run
  ID, the mismatch flag and the method version.
- `global_snapshot_changed` compares content hashes.
- A parameter whose unit differs has `status="not_comparable"`, both raw values, `delta=None`
  and `unit=None`. The reason names the resource, the parameter and both units. Run
  comparison never produces this status (D20).
- `unchanged_values` labels each unchanged parameter `re_measured_same_value` (measurement
  dates differ), `not_re_measured` (equal dates: one measurement reported twice) or
  `measurement_date_unavailable`. Run comparison does not make this distinction (D23).
- `error_parameters` is the provider's explicit list of error-type names (IBM: `gate_error`,
  `readout_error`, `init_error`). `error_values_at_one` lists each footprint resource's listed
  parameter whose value is exactly 1, per side, as given.

### Fake-run calibration against a live snapshot (M1.4b)

`RunSnapshotComparison` (`qivot/domain/snapshot.py`, method version
`qci.compare.run_snapshot.1`, ADR 0007) is directional, from a stored fake-backend run
(baseline) to one stored live snapshot (candidate), and never persisted. Deltas and date
differences are live minus fake.

- `baseline` (`FakeRunSide`): run ID, provider, fake backend name and version, snapshot source,
  the fake calibration's `calibrated_at`, the device name and version recorded in the run's
  stored properties payload, and the run's `qiskit-ibm-runtime` version from its environment
  provenance. The run's `captured_at` is not included and not used.
- `candidate` (`LiveSnapshotSide`): snapshot ID, provider, backend name and version, content
  hash, source, `captured_at` and `calibrated_at`.
- `device_mapping` (`DeviceMapping`): the explicit entry that paired the two sides, such as
  `fake_fez -> ibm_fez` from `qiskit_ibm FAKE_DEVICE_SOURCES`. Null when the fake has no
  entry. The IBM list has exactly three entries (`fake_fez`, `fake_kingston`,
  `fake_marrakesh`), each tested against the installed fake's payload.
- `footprint` and `hardware`: the run's physical footprint and the `HardwareComparison` from
  `compare_calibration` with matching units required. `global_snapshot_changed` compares the
  hashes of both raw payloads, which always differ between a fake and a live device.
- `parameters_on_one_side` (`ParameterOnOneSide`): a parameter reported by `side` only, for a
  resource both sides have. Its value on the other side is null, never 0, and its
  `ParameterComparison` is `unavailable`. A reported but unrepresentable value is not listed.
- `unit_differences` (`UnitDifference`): both units of every `not_comparable` parameter.
- `error_parameters` and `error_values_at_one`: as in snapshot comparison, per side.
- `measurement_dates` (`MeasurementDateDifference`): one entry per compared parameter, with both
  provider dates as given and `live_minus_fake`, a `calculated` `Metric` in seconds, null when
  either date is missing. `live_minus_fake_min`, `live_minus_fake_max` and
  `calibrated_at_difference` are `calculated` `Metric`s in seconds, or null.
- `run_snapshot_comparison_id` is a hash of the run ID, the snapshot ID and the method version.
  Lists are sorted by resource kind, operation, qubits and parameter, with `side` first where
  present.
- There are no device-wide gate-set, parameter-set or qubit-count fields: only the footprint
  is compared.

### Footprint calibration ages (M1.6b)

`FootprintAgeReport` (`qivot/domain/ages.py`, method version `qivot.footprint_ages.1`,
[ADR 0011](adr/0011-footprint-calibration-ages.md)) is not a comparison. It states, for one
stored snapshot and one stored run's footprint, how old each calibration value is, and is
never persisted. It judges no age: there is no threshold, label or score.

- `as_of` and `as_of_source` (`given` with `--as-of`, `now` otherwise, to the second).
- `snapshot` (`AgeSnapshotSide`): the snapshot's identity, `calibrated_at`, `captured_at`,
  `first_live_capture_at` (the earliest `live_capture`; null when the snapshot was only looked
  up) and the capture counts by method.
- `footprint_source` (`FootprintRunSource`, `kind="run"`): run ID, provider, backend name, the
  run's calibration source and date, the device recorded in its payload, and `device_mapping`
  when a fake was accepted against its listed device. `presence_checked` and
  `missing_resources` (each missing qubit or gate named) record the presence check of a mapped
  fake.
- `groups` (`AgeGroup`): one per parameter of one resource kind and operation, sorted by
  kind, operation and parameter. Each has its `entries` (`AgeEntry`: qubits, the value and unit
  as given, `measured_at`, `age_at_capture` and `age_at_as_of`, each a `calculated` `Metric`
  in seconds or null with its own reason: `no_date`, `date_after_capture`, `no_live_capture`;
  `no_date`, `date_after_as_of`), counts, `not_reported` resources, `oldest_at_capture` and
  `oldest_at_as_of` (`OldestAge`: the age, its date and every resource holding it) and the
  `median_*` of each age (`statistics.median`). An age is never 0 for a missing date and never
  negative.
- `oldest_overall` (`OldestOverall`): every group holding the earliest dated value among values
  with an age at `as_of`, with its resources and both ages. No footprint-wide median, mean or
  score exists.
- `capture_to_as_of`: `as_of` minus the first live capture, the same for every value (negative
  when `as_of` is earlier). `age_at_capture_unavailable_reason` explains a lookup-only snapshot.
- `excluded` (`ExcludedEntry`): every value, operation or provider block that gets no age,
  with its reason and the list or reader it comes from (`rz`, `gate_length`,
  `readout_length`, `measure`, `delay`, and IBM `general` data as `unscoped`).
- `unavailable_resources`: footprint resources with no calibration entry, with the reader's
  note. `notes` and `limitations` are fixed texts.
- `age_report_id` is a hash of the method version, the snapshot ID, the footprint source and
  `as_of`. `status` is `complete`, `partial`, `unavailable` or `not_applicable`.
- Stored intervals (M1.6c, ADR 0011 section 3 and amendments a and e). `history_window`
  (`HistoryWindow`): `days` (null for all stored history), `start` (null likewise) and `end`
  (`as_of`); always set. `history_coverage` (`HistoryCoverage`, null when the report has no
  group): provider, backend, `snapshots_read`, `snapshots_without_calibrated_at` (not read),
  `earliest_calibrated_at`, `latest_calibrated_at`, `median_gap` and `largest_gap` between
  consecutive `calibrated_at` (calculated `Metric`s in seconds), `history_snapshot_set`
  (SHA-256 of the sorted IDs read) and `minimum_dates` (4). Each group's `history`
  (`GroupHistory`) has `series_with_enough_history`, `median_interval_min` and
  `median_interval_max` over its series, `bound: "upper"`, and `series` (`IntervalSeries`,
  one per entry): qubits, the stored `resource`, `snapshots_with_values`, `distinct_dates`,
  `first_date`, `last_date`, `bound: "upper"`, and `interval_min`, `interval_median`,
  `interval_max` (calculated, seconds), or `not_enough_history` with both counts when fewer
  than 4 distinct dates. Distinct dates count once, so a value carried over to later documents
  is one measurement. No ratio to an age, expected next date or threshold exists. The history
  is not part of `age_report_id`.
- Pre-flight (M1.6d, ADR 0011 section 7 and amendment f). `footprint_source` is a
  `FootprintCompilationSource` (`kind="compilation"`, discriminated from `kind="run"`):
  `method_version` (`qivot.footprint_ages.preflight.1`), provider and backend (the snapshot's
  device), `workload` (`WorkloadSource`), `compile_config` (optimization level and transpiler
  seed), `seed_transpiler_source` (`given` or `chosen`), `packages` (installed provider package
  versions), `target` (`PreflightTarget`: the builder, its fixed options and
  `stages_not_applied`, the provider-specific stages a provider backend would add) and
  `transpiled` (`PreflightTranspiled`: compiler and version, the OpenQASM 3 SHA-256 or its
  export error, depth, two-qubit gate count and operation counts; null when the snapshot has no
  configuration and nothing was compiled). The OpenQASM 3 text itself is not kept. Its
  `age_report_id` hashes the compilation source without the workload's local path. The JSON of
  a run report is unchanged.

### Check files and check reports (M2a)

A check file (`qivot/domain/checks.py`, schema `qivot.checks.1`,
[ADR 0013](adr/0013-alerts-user-defined-checks.md)) is TOML the user keeps in version
control. It is parsed into frozen models (`CalibrationValueCheck`, `CalibrationAgeCheck`); it
is never stored. A `CheckReport` (policy `qivot.check.v1`) is the outcome of every check of
one file at `as_of`, and is never persisted (rule 8).

- `check_report_id` hashes the policy version, the file's SHA-256, `as_of` and each check's
  name and snapshot ID; `file` gives the path as given, the SHA-256 and the file schema.
- `summary`: `met`, `not_met` and `not_evaluated`, each `{count, checks}` with names in file
  order.
- `checks` (`CheckResult`): the outcome, the method (`qivot.check.calibration_value` or
  `qivot.check.calibration_age`, version 1), the condition in the file's terms, the file's
  keys, `snapshot` (`CheckSnapshot`: the snapshot with the newest live capture at or before
  `as_of`, and `capture_to_as_of`, a `calculated` `Metric` in seconds; set also when the
  snapshot is older than its limit and not used), `footprint` (`CheckFootprint`: the run, its
  backend, its qubits and distinct operations, and for a fake the mapped device and the
  mapping list), `watched_resources` (the qubits of every matching resource), `readings` (one
  `ResourceReading` per provider entry of a matching resource: the provider's value and unit,
  its date and `age_at_as_of` from the ages report, and `beyond_limit`, null with
  `unusable_reason` when the entry has no usable value or age), the counts of distinct
  resources (`matching_resources`, `beyond_limit`, `within_limit`, `without_usable`),
  `extreme` (`ReportedExtreme`: the largest value for `any_above`, the smallest for
  `any_below`, or the oldest age with its date, every resource holding it, and whether it
  covers all matching resources or only those with a usable value; null when none has one),
  `reasons` when the check could not be evaluated, and `available` (the footprint's
  operations and parameters) when nothing matched.
- `limitations`: ADR 0013 limitations 1, 5, 7 and 8, the ones that apply to calibration
  checks.

## R1: where records live, and how they are selected

R1 ([ADR 0009](adr/0009-packaging-and-first-run.md)) changes no record schema, store schema
or JSON output.

- **Package version.** `qci_version` is `qivot.__version__`. `provenance.environment.packages`
  keeps Qivot's version under the key `qci`, its name before the rename (ADR 0010); since
  0.1.0 it is the version of the installed distribution `qivot`. Snapshot `environment` does the
  same. Older runs record `0.0.1` under the same key, so `qivot compare` reports the package
  version difference as an environment change, as for any version change.
- **Store location.** Runs and snapshots live in one `qci.db`: `$QIVOT_HOME/qci.db` when
  `QIVOT_HOME` is set and non-empty, else `$QCI_HOME/qci.db` (the variable's name before the
  rename, ADR 0010), otherwise a per-user directory (`~/Library/Application Support/qivot` on
  macOS, `%LOCALAPPDATA%\qivot` on Windows, `$XDG_DATA_HOME/qivot` or `~/.local/share/qivot`
  elsewhere). `qivot where` prints the path. Stores from earlier versions, `./.qci/qci.db`
  from before R1 and the R1b per-user `qci/qci.db`, are never moved: commands print a note with
  the `QIVOT_HOME` setting that keeps using each. The file name `qci.db` and the store schemas
  are unchanged by the rename, so every existing store opens as before. Runs can be compared
  only within one store.
- **Selectors are not identities.** `qivot show`, `qivot compare` and the snapshot commands accept
  an ID, a unique ID prefix of 8 or more characters, or `[BACKEND:]latest[~N]`. Runs are
  ordered by `run_id` (ULID: millisecond time, then random bits), so two runs created in the
  same millisecond have no known order and a `latest` selector that lands on either is
  reported as ambiguous. Snapshots are ordered by `calibrated_at`, the provider's stamp, not
  by when Qivot stored them. A selector is resolved at the moment a command runs, against the
  current store, and is never stored: the same selector can name a different record later.
- **The summary is a view.** The default text of the three comparison commands is a summary,
  and its calibration magnitudes are `Metric`s with `EvidenceKind.CALCULATED`, method
  `qci.summary.magnitude`, version 1. They are computed from the comparison on the text path,
  never stored and never part of `--json`.

## Deferred concepts (not modeled in M0)

These appear in the product vision. They will be modeled when a milestone needs them, with an
explicit migration.

| Concept | Expected milestone |
|---|---|
| `ContentRef` and blob store | M0.5 |
| Ideal distribution, Hellinger fidelity, TVD metrics | M0.5 |
| `Comparison` (see below) | M1, built |
| `Regression` and baselines | after M1 |
| `Attribution` and `Evidence` (method, version, confidence, uncertainty) | later |
| Experiment grouping and repeated executions | later |
| Organizations, projects and users | when hosted or multi-user becomes real |
| Cost and validation decisions | later |
| Routing decisions | superseded 2026-12-26: not a Qivot goal, since Qivot does not choose devices (`docs/product.md`) |

## M1 Comparison (computed, never persisted)

Comparisons are directional: **baseline → candidate**. Every `delta` is candidate minus
baseline. All models live in `qivot/domain/comparison.py`.

```
Comparison
├── schema_version: 1
├── comparison_id      hash_json({baseline_run_id, candidate_run_id, engine_version,
│                      observables_hash, policy_hash})
├── engine_version     "qci.compare.engine.4"
├── policy: ComparisonPolicy (version "qci.compare.v3", gate rules,
│                      distribution_null_resamples,
│                      sampling_floor_requires_distinct_simulator_seeds), policy_hash
├── baseline_run_id, candidate_run_id
├── status             overall ComparisonStatus
├── source / environment / logical_circuit / compilation / execution / backend
│                      explicit per-section models built from typed helpers:
│                      ValueComparison (exact, optional numeric delta), SetComparison,
│                      MappingComparison, CounterComparison
├── baseline_footprint, candidate_footprint: PhysicalFootprint
├── footprint: FootprintComparison
├── hardware: HardwareComparison
├── baseline_counts, candidate_counts    raw results, always shown when present
├── distribution: DistributionComparison (TVD, Hellinger distance as calculated Metrics;
│                      sampling_floor: SamplingFloor | null for TVD;
│                      sampling_floor_unavailable_reason: str | null)
├── observables: list[ObservableComparison], sorted by name; [] when none requested
│                      spec: ObservableSpec (name, kind "bitstring_set_probability",
│                        bitstrings sorted and unique, classical_register | null,
│                        bit_order "provider_counts_key")
│                      baseline / candidate: ObservableSide (k, n, estimate k/n calculated,
│                        Wilson 95% bounds statistical)
│                      difference: ObservableDifference (delta candidate minus baseline
│                        calculated, Newcombe 95% bounds statistical | null)
│                      difference_unavailable_reason: str | null
└── limitations        fixed text: no regression, improvement or causal claims
```

`observables_hash` is the canonical hash of the requested observables, sorted by name, so the
same request always gives the same `comparison_id` and a different request a different one.
Bitstrings are provider counts keys verbatim. For Qiskit, classical bit 0 is the rightmost
character. The Wilson and Newcombe functions in `qivot/compare/proportions.py` take integer
(k, n) arguments only. Converting bitstring counts to (k, n) is a separate function in
`qivot/compare/observables.py` (ADR 0006).

Observables follow the same shared-seed rule as the TVD sampling floor, under the same policy
flag. When both runs were simulated with the same non-null simulator seed, each run's estimate
and Wilson interval and the point delta are still reported, but the Newcombe bounds are null
and `difference_unavailable_reason` says why. The reason is null when the interval is computed
and when the gate failed. If a run has no counts in the register, the observable is
`unavailable`.

The output contains no generation timestamp, so the same two runs always produce byte-identical
JSON.

### Status vocabulary

| Status | Meaning |
|---|---|
| `unchanged` | Compared, and no difference found |
| `changed` | Compared, and a difference found. This is an observation, not a judgment. For result distributions it means the observed empirical distributions differ, not that the underlying probability distribution changed or that the difference is statistically significant. |
| `partially_comparable` | Some evidence compared, some not, for example when footprints differ |
| `not_comparable` | Both sides exist, but comparing them would be invalid, for example a dynamic circuit or a changed logical circuit |
| `unavailable` | Required evidence is missing on at least one side |

The words better, worse, regression and improvement are never used.

### PhysicalFootprint semantics

The footprint is extracted from the final transpiled OpenQASM 3, scanning top-level statements
only. See ADR 0004.

- `operations` lists each distinct (name, ordered physical qubits) with its count. Barriers are
  excluded. Measure, reset and delay are included.
- `qubits` is every physical qubit referenced by a non-barrier instruction. `measured_qubits` is
  the subset that is measured.
- `initial_layout[v]` is the physical qubit assigned to logical qubit v before routing.
  `final_layout[v]` is the physical qubit holding v's state at the end. The initial mapping,
  the executed operations and the final mapping are three distinct things.
- `status` is `unsupported_dynamic` for control flow, which is never flattened. It is
  `unavailable` when QASM3 is missing, unparseable or contains unsupported constructs.

### Hardware comparison rules

- `global_snapshot_changed` compares hashes of the whole raw provider payload, including unused
  hardware.
- Calibration is compared only for physical resources present on **both** sides: the same
  qubit, or the same operation name on the same ordered qubits. A value on one physical qubit is
  never compared with a value on a different qubit.
- **Definition.** "Relevant hardware" means calibration data associated with physical
  resources the workload actually used. It does not mean a parameter is known to affect
  workload performance, and a relevant calibration change is not a claim that it caused an
  observed result change.
- `relevant_hardware_changed` takes one of three values:
  - **true** if any shared, available parameter value differs.
  - **false** if the footprints are identical and every relevant value is available and equal.
  - **null** if the footprints differ, or if some relevant value is unavailable.
- Calibration date changes are listed separately from value changes.
- IBM `general` pairwise data uses ambiguous key encodings and is listed as excluded.

### Distribution comparability gate

TVD and Hellinger distance are computed only when all of these hold:
- Both runs succeeded with results.
- The logical OpenQASM 3 text is present and identical on both sides.
- The provider is the same.
- There is exactly one classical register, with the same name on both sides.
- Bitstring widths are equal.
- Neither circuit is dynamic.

Otherwise the status is `not_comparable` with every failing reason listed, or `unavailable` if a
result is missing, and the raw counts are still shown.

The metrics are defined as follows:
- `tvd = ½ Σ |p − q|`
- `hellinger_distance = sqrt(½ Σ (√p − √q)²)`. This is not Qiskit's `hellinger_fidelity`.

Both are empirical point estimates. Hellinger distance has no sampling floor.

When the gate passes, `sampling_floor` reports how large TVD is expected to be from sampling
alone, at the observed shot counts (`qivot/compare/sampling.py`). H0 is that both runs sampled one
shared distribution, estimated by the pooled plug-in estimate. Each of B resamples
(`policy.distribution_null_resamples`, default 2000, minimum 100) draws each run at its own shot
count. The null TVD quantiles p50, p95 and p99 and the Monte Carlo p-value `(1 + #{null_tvd >=
observed_tvd - 1e-12}) / (B + 1)` are `statistical` Metrics. The p-value is itself a Monte Carlo
estimate: its `uncertainty` is the standard error `sqrt(p(1 − p) / (B + 1))` (p-value method
version 2). The seed is the leading 53 bits of the `comparison_id` digest, stored as a JSON
integer, and `rng` records the installed numpy version. `sampling_floor` is null for
`not_comparable` and `unavailable` distributions. It is also null when both runs executed on
simulator backends with the same non-null `seed_simulator` (policy
`sampling_floor_requires_distinct_simulator_seeds`, default true): the two samples are then
not independent, and the floor assumes independent samples. This holds whether or not the
compiled circuits differ. `sampling_floor_unavailable_reason` then says so. It is null whenever
the floor is computed and when the gate failed, since `reasons` already explains that case. The
floor is evidence, not a verdict, and always carries four caveats: it makes no causal claim;
the plug-in estimate cannot resample unobserved outcomes, so sparse floors are slightly
underestimated; it assumes i.i.d. shots within a run; and no multiple-comparison correction is
applied.

A `changed` distribution status, meaning a nonzero TVD or Hellinger distance, says only that
the **observed empirical** result distributions differ. It does not establish that the
underlying probability distribution changed, nor that the difference is statistically
significant. Seeded or repeated runs can differ by sampling noise alone.
