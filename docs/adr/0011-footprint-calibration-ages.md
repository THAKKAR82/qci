# ADR 0011: Footprint calibration ages and pre-flight

- **Status:** Accepted (2026-12-25, with the user's answers and amendments a to f; see
  "Decisions of 2026-12-25" at the end)
- **Date:** 2026-12-25 (proposed and accepted)
- **Milestone:** M1.6 (`PLAN.md`). This ADR is M1.6a, design only. It resolves D25 and the
  adapter list of D24, and sets the order of the later M1.6 sub-steps.

## Context

D25 asks Qivot to report, for a workload's physical footprint, how old each relevant
calibration value is. A user about to run a circuit, or reading a run afterwards, wants to
know when the provider last dated the T1, readout and gate values of the qubits and
connections the circuit uses. Qivot can answer this from data it already stores: every
parameter in an IBM properties payload carries its own provider date (`measured_at` in
`Measurement`, `calibrated_at` in `CalibrationValue`), and footprints are derived from
transpiled OpenQASM 3 (ADR 0004).

The report states ages. It does not judge them. There is no threshold, no "too old" label
and no score.

### What M1.5d found (exploratory, ADR 0008 section 8)

Over one dense week on three devices (15 footprint qubits, about hourly documents),
`T1`, `T2`, `sx` `gate_error` and `cz` `gate_error` were re-measured about daily (median
interval 24.5 to 25.8 h on all 60 series), and `readout_error`, `prob_meas0_prep1`,
`prob_meas1_prep0` and `init_error` every 1.3 to 4.9 h on most series, with exceptions on
single qubits (one at 24.5 h, one at 26.0 h, two with a single measurement in the week).
Cadence differs by parameter, by device and by qubit, and was observed on one week only.
This ADR therefore hard-codes no cadence. Where context is shown, it comes from the user's
own stored snapshots (section 3).

### Facts from the code and the committed fixture

Checked on 2026-12-25 against `main` at `0cb0467`, the installed `qiskit` 2.5.2 and
`qiskit-ibm-runtime` 0.50.0, and the committed fixture `tests/fixtures/snapshots/ibm_fez.json`.
No store was opened and no network call was made.

- `CalibrationSnapshot.captured_at` is when Qivot first stored this content, whatever the
  capture method. Content is deduplicated, so one snapshot can have several captures.
  `SnapshotRepository.captures(snapshot_id)` returns every capture, oldest first, with its
  `method` (`live_capture` or `historical_lookup`) and, for a lookup, `requested_before`.
- For a historical lookup, `captured_at` is when Qivot made the request (ADR 0008 section 3),
  which can be up to 365 days after the document's stamp.
- `IbmPropertiesCalibrationReader.select` returns, per footprint qubit, every qubit
  parameter (`T1`, `T2`, `readout_error`, `prob_meas0_prep1`, `prob_meas1_prep0`,
  `init_error`, `readout_length` in the fixture), and per footprint operation, its gate
  parameters (`gate_error`, `gate_length`). `measure` has no gate parameters: readout is
  reported under the measured qubit. `delay` has no calibration. `general` entries are
  excluded (D14), and `measure` gate entries are not read (D22).
- In the fixture, `rz` `gate_error` and `gate_length` are 0 and dated with the document
  stamp (D24, M1.5d P4). `gate_length` of `sx` and `cz`, and `readout_length`, carry the date
  of the same resource's error measurement, while `reset` and `measure` gate lengths carry the
  document stamp. A configured duration's date can therefore follow a measurement of another
  quantity or the document, but it never dates a measurement of the duration itself.
- In the fixture, dates within one footprint differ widely: for qubit 0, `readout_error` is
  dated minutes before the document stamp and `init_error` about four weeks before it.
- The measurement table is indexed by `(resource, parameter)`, so a footprint's history across
  stored snapshots can be read with one query and no schema change.
- The installed `qiskit-ibm-runtime` 0.50.0 has `convert_to_target(configuration, properties,
  ...)` in `utils/backend_converter.py`, with `QasmBackendConfiguration.from_dict` and
  `BackendProperties.from_dict`. It builds a transpiler `Target` from stored payloads with no
  network call. The installed `qiskit` 2.5.2 preset layout stage (`VF2Layout`,
  `VF2PostLayout`) scores candidate layouts with an error map built from the target, so the
  qubits chosen depend on the calibration the target was built from.
- `extract_footprint(qasm3, layout)` in `compare/footprint.py` derives a footprint from QASM
  text and a layout, without a `Run`.
- `adapters/qiskit_ibm/jsonable.py` has `to_jsonable` but no decoder. Payloads are tagged
  losslessly (`$datetime`, `$complex`, non-finite floats), so a decoder is possible.

## Decision

### 1. Two ages, never merged

For each in-scope calibration value with a provider date `measured_at`, the report gives two
calculated ages, side by side, never added, averaged or replaced one by the other:

| Age | Definition | Question it answers |
|---|---|---|
| `age_at_capture` | `captured_at` of the snapshot's earliest `live_capture` minus `measured_at` | How old was this value when Qivot read it from the provider? |
| `age_at_as_of` | `as_of` minus `measured_at` | How old is this value at the stated time? |

Each is a `Metric` with `kind=calculated`, unit `s`, and its own method and method version
(section 8). Both are null when `measured_at` is missing, never 0.

**`as_of`.** It defaults to the current UTC time at the start of the command, truncated to
whole seconds. The user can set it with `--as-of`, an ISO 8601 date-time with an explicit
offset (`2027-01-11T06:30:00Z`); a value with no offset is a usage error, since a local
time would make the output depend on the machine. The chosen `as_of`, and whether it was
given or defaulted (`as_of_source`: `"given"` or `"now"`), are always printed, in text and
JSON. With `--as-of` given, output is byte-identical across invocations on the same store.

**One constant between them.** Within one snapshot every value shares one capture time, so
`age_at_as_of - age_at_capture` is the same for every value: `as_of` minus the capture
time. The report prints it once (`capture_to_as_of`). The ordering of values by age is
therefore the same under both ages, and the parameter holding the oldest value is the same.
Both ages are still reported per value, as they answer different questions and a reader
should not have to add the constant.

**Historical lookups.** A snapshot reached only by historical lookup has no live capture.
Its `captured_at` is a request time, not a time at which the document was current, so
`age_at_capture` is null for every value, with one report-level reason: "This snapshot was
obtained only by historical lookup. Its captured_at is the request time, so ages at capture
are not reported." `age_at_as_of` is reported as for any snapshot. A user who wants ages at
a past time sets `--as-of` to that time. The report then also says that backfilled history
is documents by provider stamp time, not what a user would have seen at a given time (D21,
ADR 0008). A snapshot first stored by lookup and later read by a live capture uses that live
capture's time.

Alternatives considered:

- **One age only, at `as_of`.** Simpler, but it loses what the value's age was when it was
  read, which is the age a run made at capture time would have met. Rejected.
- **One age only, at capture.** Reproducible without `--as-of`, but it says nothing about
  the present, which is the pre-flight question. Rejected.
- **A combined or "effective" age.** No defensible combination exists, and any combination
  hides which question is answered. Rejected.
- **Age at the document stamp** (`calibrated_at` minus `measured_at`) as a third age. It is
  always available, also for lookups, but the stamp is the provider's own time, not a time
  anyone read the document, and a third number adds reading cost. Rejected for M1.6
  (user decision, 2026-12-25).
- **Using the snapshot's `captured_at` directly.** Wrong for lookups (request time) and, after
  deduplication, it is the first capture of any method. Rejected in favor of the earliest
  live capture.

### 2. What is reported per parameter

The unit of reporting is a **parameter group**: one parameter of one resource kind, with the
operation name for operations, for example `qubit T1`, `sx gate_error`, `cz gate_error`.
For each group:

- **Entries:** one per footprint resource, with `qubits`, `value` and `unit` as the provider
  gave them, `measured_at`, `age_at_capture`, `age_at_as_of`, and `age_unavailable_reason`
  (null, `no_date`, `date_after_as_of` or `date_after_capture`; section 5).
- **Counts:** resources in the footprint for this group, entries with an age, entries
  without one (by reason), and footprint resources that do not report the parameter.
- **Oldest:** the largest `age_at_capture` and the largest `age_at_as_of`, with the
  `measured_at` they come from and every resource holding that date (ties are all listed,
  sorted by qubits; none is picked).
- **Median:** the median of each age over the entries that have one, as a calculated
  `Metric` (`statistics.median`, so the mean of the two middle values for an even count, as
  `qci.summary.magnitude` does). With one entry it equals that entry. With none it is null.

**Footprint level.** One footprint-wide figure is reported: `oldest_overall`, which always
names its parameter group, every resource holding it, its `measured_at` and both ages. No
footprint-wide median, mean or score is computed: a median over `T1` and `readout_error`
mixes values re-measured at different rates and would describe neither.

Alternatives considered: a single "footprint age" (rejected: it hides the parameter); per
resource instead of per parameter (rejected as the primary view, since one qubit's `T1` and
`readout_error` follow different cadences; the entries still carry every resource, so a
per-resource view can be rendered later without a model change); the newest value per group
(not needed for D25; can be added in a later version).

### 3. Context: re-measurement intervals from the user's stored snapshots

An age is easier to read next to how often the same value has been re-dated. Qivot shows
this only from the user's own stored snapshots, never from a built-in cadence.

- **Series.** For each footprint resource and in-scope parameter, the distinct `measured_at`
  dates of that `(resource, parameter)` across every stored snapshot of the same provider and
  backend, live or historical, whose `calibrated_at` is at or before `as_of`, keeping dates at
  or before `as_of`. Distinct dates count as distinct measurements, as in M1.5d: a value
  carried over to later documents with the same date is one measurement.
- **History window (amendment e, 2026-12-25).** `--history-days N`, a positive whole number,
  limits the history to stored snapshots whose `calibrated_at` is within N days before
  `as_of` (`as_of` minus N days, inclusive, to `as_of`). The default is all stored history up
  to `as_of`. The window used is always shown, in text and JSON (`history_window`: the number
  of days or null, its start or null, and its end, `as_of`). Reason: a store can mix dense and
  sparse sampling, and the median interval then mostly reflects how often snapshots were
  stored. The window selects snapshots only; the dates those snapshots carry are kept as
  given, as in the series rule above.
- **Minimum history.** At least 4 distinct dates (3 intervals) per series. Below that, the
  series has no interval figures, and the report says, for example: "not enough stored
  history: 2 distinct measurement dates of cz(1,2) gate_error in 12 stored snapshots of
  ibm_example; at least 4 are needed." The minimum is a constant of the method version, not
  a user option.
- **Figures** per series with enough history: the number of distinct dates, the first and
  last date, and the minimum, median and maximum interval between consecutive dates, each a
  calculated `Metric` in seconds. Per parameter group: how many series have enough history,
  and the range of their median intervals.
- **Upper bounds, never a cadence (amendment a, 2026-12-25).** An interval is the gap
  between two consecutive distinct measurement dates seen in the user's stored snapshots. A
  re-measurement between two captures can be missed, so each interval is labeled, in text and
  JSON, as an upper bound on the provider's interval (`bound: "upper"` beside every interval
  `Metric`, and "stored interval, upper bound" in text). Beside it the report shows the
  number of distinct dates of the series and the spacing of the stored snapshots it was read
  from (their count and the largest and median gap between consecutive `calibrated_at`
  values). The report never calls an interval the provider's cadence or schedule.
- **Coverage of the store.** Per device: the number of stored snapshots read, the earliest and
  latest `calibrated_at` among them, the largest gap between consecutive `calibrated_at`
  values, and `history_snapshot_set`, the SHA-256 of the sorted snapshot IDs read. Documents
  the user never stored are not seen, so an observed interval is an upper bound on the
  provider's interval whenever the store has gaps; the largest gap shows how large such gaps
  are. The set hash shows whether two reports read the same history: adding captures or
  backfill changes it.
- **Never computed:** a ratio of an age to an interval, an expected next measurement, a
  threshold, or any label derived from comparing the two. Ages and intervals are shown side by
  side, and the reader compares them.

Alternatives considered: a built-in cadence table from M1.5d (rejected: one week, 15 qubits,
three devices, and the user asked for none); a threshold the user sets (rejected for M1.6: it
turns a report into a check, which belongs to the later M2 policy work); intervals pooled
over all qubits of a group (rejected as the primary figure: M1.5d found per-qubit exceptions;
the per-group range of series medians shows spread without pooling).

### 4. Exclusions: values that are not physical measurements (D24)

The IBM adapter gets an explicit list, in `adapters/qiskit_ibm/calibration.py`:

```python
NON_MEASUREMENT_PARAMETERS: Mapping[tuple[str | None, str | None], str] = {
    ("rz", None): (
        "virtual gate: rz is applied in software and every rz parameter carries "
        "the document stamp (D24, M1.5d P4)"
    ),
    (None, "gate_length"): "configured duration, not a measured value (D24)",
    (None, "readout_length"): "configured duration, not a measured value (D24)",
}
"""(operation or None for any, parameter or None for any) -> reason. Explicit and exact;
names are never matched by substring. A parameter not listed is treated as a measurement."""
NON_MEASUREMENT_PARAMETERS_NAME = "qiskit_ibm NON_MEASUREMENT_PARAMETERS"
```

The key `(operation, parameter)` uses `None` for "any": `("rz", None)` excludes every
parameter of `rz`; `(None, "gate_length")` excludes `gate_length` of every operation. For a
qubit parameter the operation is `None` and only `(None, parameter)` keys apply. When two
keys match (`rz` `gate_length`), the operation-specific key's reason is reported, so each
excluded entry appears once.

- **Core stays provider-neutral.** `core/ports.py` gets a `NonMeasurementIndex` protocol with
  `reason(operation: str | None, parameter: str) -> str | None` and a `source` string. Core
  and `qivot.compare` never name `rz` or `gate_length`.
- **Reported, never dropped.** Every excluded entry of the footprint appears in `excluded`
  with its resource, parameter, the reason, and the list's name. The text summary gives a
  count per reason, and `--verbose` lists them all. Excluded entries are not in any group,
  oldest or median.
- **Existing exclusions** are reported in the same list, with their existing reasons:
  `general` parameters (D14), `measure` gate entries (D22, "readout is reported under the
  measured qubit"), and `delay` ("the provider reports no calibration for delay").
- **Changing the list** changes what is reported, so it bumps the report's method version.

Alternative considered: an allow-list of measured parameters, with anything unlisted excluded
as "unclassified". It errs the other way: a new measured parameter would be hidden until the
list is updated. The deny-list follows D24's wording and ERROR_PARAMETERS' style. The risk it
leaves (an unlisted configured setting gets an age) is reduced by printing the parameter
names of every group, so an unfamiliar name is visible. The explicit exclusion list, with
parameter names always shown, was confirmed by the user on 2026-12-25.

### 5. Edge cases

| Case | Report |
|---|---|
| Value with no `measured_at` | Entry kept, both ages null, `age_unavailable_reason="no_date"`, counted. Never 0. |
| `measured_at` after `as_of` | `age_at_as_of` null, reason `date_after_as_of`. No negative age, no clamping to 0. `age_at_capture` is still given if valid. |
| `measured_at` after the live capture | `age_at_capture` null, reason `date_after_capture` (a provider date later than the read, for example clock offset). `age_at_as_of` is given if valid. |
| `as_of` before the live capture, or before the snapshot's `calibrated_at` | Report produced, with a note naming both times: ages at `as_of` then describe a document Qivot had not read, or that was not yet stamped, at `as_of`. |
| Value unavailable (non-finite, complex, redacted) but dated | Entry kept with `value=null` and both ages, as the date is still the provider's. |
| Parameter not reported on a footprint resource, while another footprint resource of the same kind and operation reports it (for example `init_error`, missing on many sparse M1.5d documents) | Listed in the group's `not_reported`. Not an entry, never an age of 0. |
| Footprint resource with no calibration entry at all (`available=false`) | Listed in `unavailable_resources` with the reader's note. |
| Footprint unavailable (no transpiled QASM 3, a parse problem) | `status="unavailable"`, the footprint reason, no entries. |
| Footprint dynamic (control flow) | `status="unavailable"`, reason naming `unsupported_dynamic`, no entries. |
| Run's backend differs from the snapshot's (section 6) | `status="not_applicable"`, a reason naming both, no entries, unless the run's backend is a fake mapped to that device in the adapter's explicit list (amendment b: there is no override flag). |
| Footprint resource absent from the snapshot's configuration | Presence is checked whenever the run's backend name differs from the snapshot's (mapped fakes). Any missing resource gives `status="not_applicable"`, with every missing qubit and gate named in `missing_resources` and in the reason, and no entries. A missing resource is never dropped silently. |
| Snapshot with no configuration (historical lookup, D28) | Presence cannot be checked. The report says so in a note ("presence could not be checked: this snapshot has no configuration"), `presence_checked` is false, and resources the properties payload lacks appear in `unavailable_resources`. Not an exit, as a single snapshot is read and no two devices are compared. |
| Run on a fake backend | Always a note: "This footprint was chosen when compiling for FAKE, whose layout stage read the fake's frozen calibration (calibrated DATE). A compilation for DEVICE now can choose other qubits. The ages describe these qubits only." |
| Snapshot has several live captures | The earliest one is used for `age_at_capture`. All capture counts by method are shown. |

**Status** (a new vocabulary, since this is not a comparison):

- `complete`: footprint available and every in-scope entry has `age_at_as_of`;
- `partial`: footprint available, at least one entry without `age_at_as_of`, or a
  `not_reported` parameter, or an unavailable resource;
- `unavailable`: no footprint, or no in-scope entry at all;
- `not_applicable`: the footprint and the snapshot are for different devices, or a footprint
  resource is missing from the snapshot.

`age_at_capture` being null for a lookup-only snapshot does not change the status: it has its
own report-level reason.

### 6. Command shape

**Decision: one new command, `qivot snapshot ages`, with the snapshot as the subject and the
footprint as a selector**, mirroring `qivot snapshot compare ... --footprint-run RUN`:

```text
qivot snapshot ages <SNAPSHOT> --footprint-run <RUN> [--as-of TIME] [--history-days N]
                    [--json] [--verbose]
qivot snapshot ages <SNAPSHOT> --workload PATH [--entrypoint NAME] [--seed N]
                    [--seed-transpiler N] [--optimization-level L] [--as-of TIME]
                    [--history-days N] [--json] [--verbose]                     (M1.6d)
```

- `<SNAPSHOT>` and `<RUN>` take the existing selectors (ADR 0009 section 5): full ID, unique
  prefix of 8 or more characters, `latest[~N]` for runs, `BACKEND:latest[~N]` for snapshots.
  The resolved IDs are echoed on stderr as today.
- Exactly one of `--footprint-run` and `--workload`. Compile options are accepted only with
  `--workload`.
- Read-only: both repositories open with SQLite `mode=ro`, nothing is written, and the report
  is never stored. Only `--workload` needs the `ibm` extra; no form uses the network.
- **Device check for `--footprint-run`:** the run's provider equals the snapshot's, and
  either the run's backend name equals the snapshot's, or the run's backend is a fake whose
  `FakeDeviceIndex.device_for` entry is the snapshot's device and whose recorded properties
  `backend_name` is that device (the same explicit mapping and check as `qivot snapshot
  compare-run`, ADR 0007 section 2). A mapped pair is accepted automatically, with the mapping
  shown and a note that the footprint came from the fake's layout, and the presence check
  runs. Any other mismatch is refused: the report has `status="not_applicable"`, a reason
  naming both backends and no entries. There is no `--allow-footprint-backend-mismatch` flag
  on this command (amendment b, 2026-12-25).

**Exit codes:** 0 when a report is printed, whatever its status; 1 when a selector matches
nothing or several entries, a store cannot be read, or the pre-flight compilation raises;
2 for usage errors (malformed selector, `--as-of` without an offset or unparsable,
`--history-days` not a positive whole number (amendment e), both or
neither footprint source, compile options without `--workload`, `--workload` without the
`ibm` extra, or a workload that does not load, as for `qivot run`).

**Text output** (summary; `--verbose` adds every entry, every exclusion and every series).
Illustrative, with made-up values for a made-up device:

```text
calibration ages for footprint of run 01EXAMPLERUN0000000000000A on fake_example
snapshot 01EXAMPLESNAP000000000000B  ibm_example 1.0.0  calibrated 2027-01-10 06:00:00Z
  first live capture 2027-01-10 06:30:00Z  (1 live capture, 0 lookups)
as of 2027-01-11 06:30:00Z (given)  capture to as-of 24.0 h
note: fake_example is the fake built from ibm_example calibration (qiskit_ibm FAKE_DEVICE_SOURCES)
note: This footprint was chosen when compiling for fake_example, whose layout stage read the
  fake's frozen calibration (calibrated 2026-03-01). A compilation for ibm_example now can
  choose other qubits. The ages describe these qubits only.
status: complete   footprint: qubits 0, 1, 2; cz(0,1), cz(1,2), measure, rz, sx

group               n  oldest at capture  oldest as of  held by     median at capture  median as of  stored interval, upper bound (median)
qubit T1            3  22.0 h             46.0 h        qubit 0     21.0 h             45.0 h        24.0 h to 24.5 h (3 of 3 series)
qubit readout_error 3   1.5 h             25.5 h        qubit 2      1.0 h             25.0 h         1.5 h to 2.0 h (3 of 3 series)
cz gate_error       2  48.0 h             72.0 h        cz(1,2)     36.0 h             60.0 h        not enough stored history (2 of 2 series)
sx gate_error       3  23.0 h             47.0 h        sx(0), sx(1), sx(2)  23.0 h    47.0 h        24.0 h (3 of 3 series)
...
oldest overall: cz(1,2) gate_error, dated 2027-01-08 06:30:00Z: 48.0 h at capture, 72.0 h as of
excluded (not physical measurements): 3 rz (all parameters), 5 gate_length, 3 readout_length
  [qiskit_ibm NON_MEASUREMENT_PARAMETERS]; 3 measure (readout under the measured qubit)
stored history: 12 snapshots of ibm_example, calibrated 2027-01-05 to 2027-01-10, largest gap 9.5 h,
  median gap 8.0 h; a re-measurement between two stored snapshots is not seen
An age says when the provider dated a value. It does not say how close the value is to the
device's present behavior: an old value can still describe the device, and a recent one may not.
```

Ages are printed in hours with one decimal in the summary; JSON keeps seconds. The "stored
interval" column and the "stored history" line belong to M1.6c (section 3); M1.6b prints
neither. `--verbose` prints, beside each series, its number of distinct dates.

**JSON shape** (`FootprintAgeReport` in a new `qivot/domain/ages.py`, frozen,
`extra="forbid"`), abridged:

```text
{
  "schema_version": 1,
  "age_report_id": "<sha256>",          // method version, snapshot ID, footprint source,
                                        // as_of; not the store's history
  "method_version": "qivot.footprint_ages.1",
  "status": "complete",
  "reason": null,
  "as_of": "2027-01-11T06:30:00Z",
  "as_of_source": "given",
  "snapshot": {"snapshot_id": "...", "provider": "qiskit_ibm", "backend_name": "ibm_example",
               "backend_version": "1.0.0", "content_hash": "...", "source": "live_calibration",
               "calibrated_at": "2027-01-10T06:00:00Z",
               "first_live_capture_at": "2027-01-10T06:30:00Z",
               "live_captures": 1, "lookup_captures": 0},
  "footprint_source": {"kind": "run", "run_id": "...", "backend_name": "fake_example",
                       "snapshot_source": "static_fake", "calibrated_at": "2026-03-01T00:00:00Z",
                       "device_mapping": {"fake": "fake_example", "device": "ibm_example",
                                          "source": "qiskit_ibm FAKE_DEVICE_SOURCES"}},
  "presence_checked": true,
  "missing_resources": [],
  "footprint": { ... PhysicalFootprint ... },
  "capture_to_as_of": {"name": "capture_to_as_of", "value": 86400.0, "unit": "s",
                       "kind": "calculated", "method": "as_of minus first live captured_at",
                       "method_version": "1"},
  "age_at_capture_unavailable_reason": null,
  "groups": [
    {"resource_kind": "qubit", "operation": null, "parameter": "T1", "unit": "us",
     "footprint_resources": 3, "with_age_at_as_of": 3, "not_reported": [],
     "entries": [
       {"qubits": [0], "value": 120.0, "unit": "us",
        "measured_at": "2027-01-09T08:30:00Z",
        "age_at_capture": {"value": 79200.0, "unit": "s", "kind": "calculated", ...},
        "age_at_as_of": {"value": 165600.0, "unit": "s", "kind": "calculated", ...},
        "age_unavailable_reason": null}, ...],
     "oldest_at_capture": {...Metric...}, "oldest_at_as_of": {...Metric...},
     "oldest_measured_at": "2027-01-09T08:30:00Z", "oldest_resources": [[0]],
     "median_at_capture": {...Metric...}, "median_at_as_of": {...Metric...},
     "history": {"series_with_enough_history": 3, "series": [ ... ],
                 "median_interval_min": {...}, "median_interval_max": {...}}}
  ],
  "oldest_overall": {"resource_kind": "operation", "operation": "cz", "parameter": "gate_error",
                     "resources": [[1, 2]], "measured_at": "2027-01-08T06:30:00Z",
                     "age_at_capture": {...}, "age_at_as_of": {...}},
  "excluded": [{"resource_kind": "operation", "operation": "rz", "qubits": [0],
                "parameter": "gate_error", "reason": "virtual gate: ...",
                "source": "qiskit_ibm NON_MEASUREMENT_PARAMETERS"}, ...],
  "unavailable_resources": [],
  "history_coverage": {"snapshots_read": 12, "earliest_calibrated_at": "...",
                       "latest_calibrated_at": "...", "largest_gap": {...Metric...},
                       "history_snapshot_set": "<sha256>", "minimum_dates": 4},
  "notes": [ ... ],
  "limitations": [ ... ]
}
```

Lists are sorted by resource kind, operation, qubits and parameter. Without `--as-of` the
JSON differs between invocations only in `as_of`, the ages at `as_of`, `capture_to_as_of`,
the medians at `as_of`, the history window and `age_report_id`.

Alternatives considered:

- **Extend `qivot snapshot compare-run`.** It compares a fake's calibration with a live
  snapshot; adding ages would change its output and goldens, and tie ages to fake runs only.
  Rejected.
- **Extend `qivot snapshot show`.** `show` displays a stored record; ages depend on `as_of`
  and a footprint, which are not part of the record. Rejected.
- **A top-level `qivot ages` or `qivot preflight`.** Workable, but it separates the run form
  from the workload form, or puts a snapshot report outside the `snapshot` group. Rejected in
  favor of one command with two footprint sources, named `qivot snapshot ages` (2026-12-25).

### 7. Pre-flight for a circuit that has not been run (M1.6d)

`qivot snapshot ages <SNAPSHOT> --workload PATH ...` compiles the workload once, offline,
against a transpiler target built from the snapshot's stored configuration and properties,
derives the footprint from the transpiled OpenQASM 3 with `extract_footprint` (ADR 0004),
and prints the same report. Nothing is executed and nothing is stored.

Ways to obtain the footprint, compared:

| Option | Needs | Qubits chosen from | Decision |
|---|---|---|---|
| A. Compile for the fake backend | `ibm` extra, offline | the fake's frozen calibration (for `fake_fez`, dated 2025) | Rejected: the layout stage scores with calibration that is often a year or more older than the snapshot, so the footprint answers a question nobody asked. |
| B. Compile for a target built from a stored live snapshot | `ibm` extra, offline; a snapshot with a configuration (a live capture; lookups have none, D28) | the snapshot's own error rates | **Chosen.** Same calibration for choosing qubits and reporting ages, no network, reproducible from the store. |
| C. Fetch the device's current target from IBM | `ibm` extra, a saved account, network | the provider's current calibration | Rejected as a mode of this command: only `snapshot capture` and `snapshot backfill` use the network (CLAUDE.md). A user who wants today's calibration runs `qivot snapshot capture` first and then B, which gives the same result with the network step explicit. |

Requirements and rules for B:

- The `ibm` extra (exit 2 without it, as for `qivot run`). No account and no network.
- A snapshot with a configuration payload. A lookup-only snapshot gives
  `status="unavailable"` with the reason "this snapshot has no configuration (historical
  lookup, D28); a target cannot be built from it", exit 0.
- The adapter decodes the stored payloads (a new `from_jsonable`, the inverse of
  `to_jsonable`, tested by round trip on the fixture) and calls the installed
  `convert_to_target`. Its options (`include_fractional_gates`, `filter_faulty`,
  `include_control_flow`) are fixed in the adapter, recorded in the report, and part of the
  method version: `include_fractional_gates=False` (matching a default runtime backend) and
  `filter_faulty=True` (the converter's default), decided by the user on 2026-12-25. M1.6d
  checks their behavior in the installed version before relying on them.
  `include_control_flow=True` (the converter's default; amendment f): with it a circuit with
  control flow compiles and gets the footprint's existing `unsupported_dynamic` status, instead
  of a compilation error. On the committed fixture `include_fractional_gates` and
  `filter_faulty` change nothing; their effect is tested on modified copies built in the test
  (amendment f).
- **No provider translation stage (amendment f, 2026-12-25).** IBM's runtime backends name the
  translation stage plugin `ibm_dynamic_circuits`; a bare target names none. The pre-flight
  compiles against the plain target, as `qivot run` compiles for a fake backend, whose
  `FakeBackendV2` names no plugin. The compilation note and `footprint_source` state that this
  provider-specific stage was not applied. A test checks that a static circuit gives the same
  transpiled QASM 3 with and without the plugin, so that a future difference is noticed.
- Compile options mirror `qivot run` (`--seed`, `--seed-transpiler`, `--optimization-level`,
  `--entrypoint`), with the same defaults and the same transpiler call as `qivot run`
  (optimization level 2, entrypoint `build`), except that the target replaces the backend
  (amendment c, 2026-12-25). The report's `footprint_source` records `kind: "compilation"`,
  the workload's source hash, the compile configuration, the transpiled QASM 3 hash, the
  `qiskit` and `qiskit-ibm-runtime` versions, and the target-building options.
- **Seed (amendment c, 2026-12-25).** If no transpiler seed is given (neither
  `--seed-transpiler` nor `--seed`), Qivot chooses one, uses it, prints it, and records it in
  `footprint_source` with `seed_transpiler_source: "chosen"` (`"given"` otherwise). Every
  pre-flight compilation is therefore seeded and can be repeated with the printed seed.
- **Not implying the same qubits later.** The report always carries this note: "These qubits
  were chosen by one offline compilation against this snapshot's configuration and error
  rates, with transpiler seed S and optimization level L, using qiskit V. A later compilation,
  by Qivot or by the provider's service, with other seeds, settings, software versions or
  calibration, can choose other qubits. Nothing was executed." Amendment f appends the stage
  that was not applied: "Not applied: the translation stage plugin ibm_dynamic_circuits, which
  the provider's runtime backends name; the plain target was used, as qivot run uses for a
  fake backend." (the plugin and its wording come from the adapter). When Qivot chose the seed
  it adds: "No transpiler seed was given, so Qivot chose S. Use --seed-transpiler S to repeat
  this compilation." (M1.6d: "Use" replaces the proposal's "Pass", which the word check of
  section 9 refuses.)
- **Default text (amendment f).** Right after the "Oldest" line, the summary gives the chosen
  qubits, the two-qubit gate count, the transpiler seed with its source and the optimization
  level, says that nothing was executed, and says that another seed can choose other qubits.
- `--as-of` and `--history-days` work as with `--footprint-run` (amendment f).
- A workload whose circuit has control flow gets the existing footprint status
  `unsupported_dynamic` and the report status `unavailable` with the footprint's reason, exit
  0, never an error (amendment f).
- Nothing is persisted: a compilation that was not executed is not a run (ADR 0003), and
  storing it would need a new record type. The JSON report holds everything needed to repeat
  it.

### 8. Versioning and what does not change

New identifiers, all new and none replacing an existing one:

| Identifier | Where |
|---|---|
| `qivot.footprint_ages.1` | `FootprintAgeReport.method_version`, hashed into `age_report_id`. Covers the age definitions, the exclusion list, the status rules, the minimum history of 4 dates and the median definition. |
| `age_at_capture`, method `first live captured_at minus measured_at`, version `1` | per-entry `Metric` |
| `age_at_as_of`, method `as_of minus measured_at`, version `1` | per-entry `Metric` |
| `capture_to_as_of`, `oldest_*`, `median_*`, interval and gap figures, version `1` | calculated `Metric`s |
| `qivot.footprint_ages.preflight.1` | the target-building options and compilation rules of section 7 (M1.6d) |

The `qivot.` prefix is used for new identifiers; ADR 0010 keeps every existing `qci.`
identifier as it is.

Unchanged, confirmed by tests in each implementation step: `ComparisonPolicy.version`
(`qci.compare.v3`), `ENGINE_VERSION` (`qci.compare.engine.4`), `qci.compare.snapshot.1`,
`qci.compare.run_snapshot.1`, `qci.summary.magnitude`, every comparison ID, every file under
`tests/golden/`, the run schema, the snapshot schema (`snapshot_db_schema = 2`), existing
stores (read only; no table, column or index added), and the output of every existing
command. The new history read is a repository read method over the existing tables. No
upcast is needed, since reports are never stored.

### 9. Output wording and limitations

Rendered and JSON output contain none of the rule 8 words, nor `significan`, `verdict`,
`caus`, `degrad`, `stale`, `outdated`, `accurate`, `realistic`, `adequate`, `fresh`,
`expired`, `out of date`, `up to date` or `trust`, matched case-insensitively and checked by
a test. The milestone name appears only in docs.

The report emits exactly these limitations, in order:

1. "Ages are calculated from provider dates. Each date is the provider's timestamp for a
   value, shown as given. Qivot cannot check when, or whether, a value was measured."
2. "An age says when the provider dated a value. It does not say how close the value is to
   the device's present behavior: an old value can still describe the device, and a recent
   one may not."
3. "Ages at capture use the first live capture of this snapshot. Ages as of use the stated
   as-of time. The two differ by the same amount for every value and are never combined."
4. "Values that are not physical measurements, such as virtual gates and configured
   durations, are listed as excluded, with the list they come from, and have no age."
5. "Stored re-measurement intervals come only from snapshots in this store. Documents that
   were not stored are not seen, so an observed interval can be longer than the provider's.
   They are not a schedule, and the provider can re-measure at any time."
6. "Relevant hardware means calibration data for the physical resources of the footprint. It
   does not mean a parameter is known to affect workload performance."
7. "This report is never stored."

### 10. Success estimate (M1.6e, out of scope here)

An estimated success probability gets its own ADR. For the record, it would need: a named
model over the same footprint and the same snapshot (for example a product over operations of
one minus `gate_error`, over measured qubits of one minus `readout_error`, and an idle-time
term from `T1`, `T2` and durations), with `EvidenceKind.MODEL_PREDICTION`, its method and
method version, and its assumptions stated; the configured durations excluded from ages here
are inputs there; the ages report stays separate and is never folded into the estimate or a
score; and validation against real executions is paid hardware use that needs its own
approval. Until then nothing in M1.6 predicts an outcome.

*Dated pointer (2026-12-26):* the estimate is designed in
[ADR 0012](0012-modeled-no-error-probability.md) (accepted 2026-12-26) as the "modeled no-error
probability". Its implementation is in the deferred backlog, unscheduled. The text above is
left as accepted on 2026-12-25.

## Plain-English summary

Every value IBM publishes about a qubit or a gate comes with a date: when IBM last set that
value. This feature reads those dates for the qubits and connections your circuit uses and
tells you how old each value was when Qivot captured the calibration, and how old it is at a
time you choose (now, unless you say otherwise). It does not tell you whether that is a
problem.

**Worked example (all numbers made up).** A circuit on the made-up device `ibm_example` uses
qubits 0, 1 and 2, with `cz` on (0,1) and (1,2). Qivot captured the calibration at
2027-01-10 06:30 UTC, and you ask for ages as of 2027-01-11 06:30 UTC, 24 hours later.

- Qubit 0's `T1` is dated 2027-01-09 08:30. It was 22 hours old when captured and is 46 hours
  old as of your time.
- Qubit 0's `readout_error` is dated 2027-01-10 05:30: 1 hour at capture, 25 hours as of.
- `cz(1,2)`'s `gate_error` is dated 2027-01-08 06:30: 48 hours at capture, 72 hours as of. It
  is the oldest value in the footprint, so the report names it.
- `rz` has no age: it is applied in software and its date is just the document's date, so it
  is listed as excluded, with the reason.
- Your store holds 12 captures of `ibm_example` over five days. In them, qubit 0's `T1` has 5
  distinct dates, about 24 hours apart, so the report shows that interval next to the age.
  `cz(1,2)` has only 2 distinct dates, so the report says there is not enough stored history.

You can now see that the `cz(1,2)` value is about two days old at capture while `T1` values
in your store were re-dated about daily. Qivot shows both numbers and leaves the reading to
you.

**What it does not show.** An old value is not necessarily inaccurate: a quantity can stay
put for days. A recent value is not necessarily accurate: one measurement has its own spread
(M1.5d found sizeable spread between re-measurements), and the device can change minutes
after it. A date is the provider's statement, not a proof that a measurement happened then.
The ages say nothing about how the circuit will behave, and nothing about whether to run it.
For a run on a fake backend, or a pre-flight compilation, the qubits are the ones that one
compilation chose; a later compilation can pick others.

## Sub-steps

1. **M1.6b: ages for a stored run's footprint against a stored snapshot.** Sections 1, 2, 4,
   5, 6 (`--footprint-run`), 8 and 9, without the history context. Offline, read-only.
2. **M1.6c: stored re-measurement intervals.** Section 3: the repository read method, the
   series, the minimum history, coverage and the set hash, added to the same report.
3. **M1.6d: pre-flight.** Section 7: `--workload`, the target built from a stored snapshot,
   the decoder, and the compilation note.
4. **M1.6e: success estimate design.** Its own ADR, design only (section 10).

The suggested order put pre-flight right after M1.6b. This ADR places the history context
first: it is offline and pure, reuses M1.6b's model, and lets pre-flight add only a new
footprint source to a finished report. Pre-flight brings the `ibm` extra, target building and
a decoder, which deserve a review of their own. The user confirmed this order on 2026-12-25.
Each implementation step ends with a live check that the user runs on their own store, inside
the step.

Acceptance criteria for M1.6b to M1.6e are in `PLAN.md`.

## Consequences

- **Good:** D25 is answered from stored data, with no schema change, no network and no
  change to any existing output, and with both ages visible and labeled.
- **Good:** D24's adapter list exists and every exclusion is visible in the output.
- **Good:** context comes from the user's own store, so it can be checked and grows with use.
- **Cost:** a new command, a new report model, a new port and an adapter list to maintain.
- **Cost:** without `--as-of`, output changes with time; reproducibility needs `--as-of`.
- **Known gap:** an unlisted configured parameter would get an age. Parameter names are shown
  so such a name is visible.
- **Known gap:** footprints from fake runs and pre-flight compilations are one compilation's
  choice, stated in every report.
- **Revisit when:** another provider is added (its own exclusion list), IBM adds or renames
  parameters, or M2 introduces a meaningfulness policy that might use ages.

## Findings

### M1.6b implementation (2026-12-25)

Built on the branch `docs/m1.6a-staleness-design` after the acceptance commits (user
decision). Offline tests use the committed `ibm_fez` fixture and the seeded `fake_fez` run.
Choices made where this ADR's abridged JSON left room, none changing a decision above:

- **Per-age reasons.** Each entry has `age_at_capture_unavailable_reason` (`no_date`,
  `date_after_capture`, `no_live_capture`) and `age_at_as_of_unavailable_reason` (`no_date`,
  `date_after_as_of`) instead of one `age_unavailable_reason`, since one date can fall after
  both times. A lookup-only snapshot also keeps its report-level reason.
- **Oldest per age.** `oldest_at_capture` and `oldest_at_as_of` each carry their own date and
  holders. They name the same date whenever every entry has both ages.
- **`oldest_overall` is a list:** one item per group holding the earliest date, so a date
  shared by two parameters (for example `T1` and `T2`) names both and picks neither.
- **`unscoped` exclusions.** The reader's `general` exclusion (D14) is reported with
  `resource_kind="unscoped"`, so core and the domain name no IBM block. Whole operations
  whose calibration the reader does not read (`measure`, D22, and `delay`) come from the
  adapter, with the reader as their source.
- **Limitation 5** (stored intervals) is emitted with the intervals in M1.6c; M1.6b emits
  items 1 to 4, 6 and 7.
- **`capture_to_as_of`** is a difference of two times, not an age: it is negative when
  `as_of` is before the first live capture, beside the note of section 5.

On the fixture, at `as_of` 24 h after the capture, every group of the five-qubit GHZ-star
footprint has all five entries with both ages; `T1` holds the earliest date on all five
qubits (25.0 h at capture). The live check on the user's own store passed on 2026-12-25
(below).

**Default text layout (user decision, 2026-12-25, before the live check).** The summary now
differs from the illustration in section 6; JSON, identifiers and calculations are unchanged.
It opens with the answer ("Oldest: qubit T1, 2.0 days old as of TIME (25.0 h at capture), on
all 5 qubits."), prints ages and capture-to-as-of of 48 h or more in days and shorter ones in
hours, each with one decimal, keeps group, n, both oldest ages and the holders in its table
(medians move to `--verbose`), shortens holders to "all 5 qubits" or "qubits 141, 143",
gives the exclusions as one line (values that are not physical measurements, and calibration
not read for a footprint resource), and merges the mapping and fake-layout notes into one
line. `--verbose` keeps every entry, median, resource, exclusion and the full notes and
limitations in `--json`.

### M1.6b live check (2026-12-25, run by the user on their own store)

- Run `01M53WS95J24M0GKV7TW2QHV4G` (`fake_fez`) against snapshot `01M53VD2ZQWXPP8FZYKN4SJEEE`
  (`ibm_fez`), with `--as-of 2026-12-25T12:00:00Z`: status `complete`, capture to as-of
  69.4 days.
- The store's SHA-256 was `9be8d4bd12e9cfac29b3e5f66ab94dcb38ff557ec665becfa790246c6e205b1b`
  before and after the commands. The two `--json` outputs were byte-identical.
- Oldest value: `init_error` on qubit 141, 6.5 days at capture and 75.9 days as of. The oldest
  value in every other group was 5.8 to 16.7 h at capture.
- 31 entries were excluded.

No calibration value is recorded here. The report states the dates and ages only; it does not
say why one value carried an older date than the others.

### M1.6c implementation (2026-12-25)

Built on the branch `feat/m1.6c-stored-intervals`, with amendment e. Offline tests use
synthetic history snapshots beside the committed `ibm_fez` capture. Choices made where
section 3 left room, none changing a decision above:

- **Window selects snapshots only.** `--history-days` limits which snapshots are read; the
  dates those snapshots carry are kept as given, also when earlier than the window's start.
- **Series per entry.** A series is formed for each resource of a group that reports the
  parameter in the report's snapshot; `not_reported` resources get none.
- **Spacing beside the intervals.** Each series gives its distinct dates and
  `snapshots_with_values`; the spacing of the snapshots read (count, median and largest gap)
  is in `history_coverage`, and in the text beside the table.
- **Snapshots without `calibrated_at`** cannot be placed in the window. They are not read and
  are counted in `snapshots_without_calibrated_at`.
- **`age_report_id` is unchanged** by the window and by the history, as section 6 says it
  does not cover the store's history.
- **No history without groups.** A report with no parameter group reads no history:
  `history_coverage` is null, and `history_window` is still shown.
- **Default text.** The table drops the word "oldest" from its age headings (its title says
  "Oldest age per parameter group") and adds the column "stored interval, upper bound" before
  "held by", with the range of the group's series medians and "(k of n)" series with enough
  history. Per-series figures are in `--verbose`.

The read takes the snapshot IDs and `calibrated_at` from `calibration_snapshots` and the rows
from `calibration_measurements` through the existing `(resource, parameter)` index; it never
selects `record_json` (test). On a synthetic store of 500 `ibm_fez` snapshots, each with the
full committed payload and all 6,652 measurement rows (1.06 GB), it returned 20,000 rows in
2.4 s on the first call and 0.66 s on later calls; the whole command took 0.45 to 1.3 s.

**Default text after the live check (user decision, 2026-12-25).** Every summary line outside
the table is wrapped at 100 columns, with continuation lines indented two more spaces; names,
IDs and footprint counts such as `rz 5` are kept whole. When `--history-days` is not given,
one line follows the stored history lines, every time and with no threshold: "Snapshots
stored at uneven spacing can lengthen these intervals; use --history-days N to choose a
window." JSON and `--verbose` are unchanged. (Amendment f, item 7, later shows this line only
when the summary table shows at least one stored interval; the spacing has no threshold.)

### M1.6c live check (2026-12-25, run by the user on their own store)

Run on the branch `feat/m1.6c-stored-intervals` at `2cbe751`, before the line wrapping and
the window hint above. Not run with `--verbose`.

- Run `01M53WS95J24M0GKV7TW2QHV4G` (`fake_fez`) against snapshot `01M53VD2ZQWXPP8FZYKN4SJEEE`
  (`ibm_fez`), `--as-of 2026-10-19T00:00:00Z`, with `--history-days 7` and without it. Both:
  status `complete`, capture to as-of 45.4 h, 31 entries excluded.
- The store's SHA-256 was `9be8d4bd12e9cfac29b3e5f66ab94dcb38ff557ec665becfa790246c6e205b1b`
  before and after the commands, the same as at the M1.6b live check. The two
  `--history-days 7` `--json` outputs were byte-identical.
- **With `--history-days 7`** (window 2026-10-12 00:00:00Z to 2026-10-19 00:00:00Z): 143
  snapshots read, calibrated 2026-10-12 00:36:37Z to 2026-10-18 23:41:06Z, median gap 1.0 h,
  largest gap 16.4 h. Range of the series' median stored intervals, each an upper bound:

  | Group | Median intervals | Series with 4 or more dates |
  |---|---|---|
  | `cz` `gate_error` | 24.9 h | 5 of 5 |
  | `sx` `gate_error` | 24.6 h to 24.7 h | 5 of 5 |
  | qubit `T1` | 24.5 h | 5 of 5 |
  | qubit `T2` | 24.5 h | 5 of 5 |
  | qubit `init_error` | 1.7 h to 2.7 h | 4 of 5 |
  | qubit `prob_meas0_prep1` | 1.5 h | 5 of 5 |
  | qubit `prob_meas1_prep0` | 1.5 h | 5 of 5 |
  | qubit `readout_error` | 1.5 h | 5 of 5 |

- **Without a window** (all stored history up to `as_of`): 226 snapshots read, calibrated
  2025-10-23 23:57:39Z to 2026-10-18 23:41:06Z, median gap 1.3 h, largest gap 7.7 days. The
  ranges were 4.9 to 5.0 days for `cz`, `sx`, `T1` and `T2`, 4.8 days for `readout_error` and
  both `prob_meas*`, and 3.8 h to 5.0 days for `init_error`, all with 5 of 5 series. The
  sparse backfill, about five days apart, sets the median when the whole store is read: the
  case amendment e was added for.
- **Comparison with M1.5d** (`docs/experiments/2026-10-calibration-history.md`, section
  (c) item 1, dense set, whose week is the same 2026-10-12 to 2026-10-19 window). The study
  found 24.5 to 25.8 h for `T1`, `T2`, `sx` and `cz` on all 60 series, about 1.5 h on
  `ibm_fez` for `readout_error` and `prob_meas*`, 1.3 to 4.9 h for `init_error` on most
  series, and a single measurement in the week for `ibm_fez` qubit 141 `init_error`. The
  7-day figures agree: 24.5 to 24.9 h, 1.5 h, 1.7 to 2.7 h, and 4 of 5 `init_error` series
  with enough history. Both are read from documents in the same store, so this is a check of
  the implementation against the study's analysis, not an independent measurement.

No calibration value is recorded here: only dates, intervals, counts and the store hash.

### M1.6d implementation (2026-12-25)

Built on the branch `feat/m1.6d-preflight`, with amendment f. Checked against the installed
`qiskit` 2.6.3 and `qiskit-ibm-runtime` 0.50.1 (the facts above were checked against 2.5.2 and
0.50.0); no store was opened and no network was used. Choices made where section 7 left room,
none changing a decision above:

- **Redacted entries.** The stored configuration carries `{"$redacted": "key"}` in place of
  `url` (ADR 0005, section 4). `from_jsonable` is a strict inverse of `to_jsonable` and refuses
  that tag, so the adapter first omits every mapping entry whose value is a redaction tag; the
  original is not stored and the converter does not read it. A redaction tag inside a list
  would still be refused (exit 1).
- **The compilation.** `transpile(circuit, target=..., optimization_level=...,
  seed_transpiler=...)`, `qivot run`'s call with `target=` in place of `backend=`. On the
  committed fixture, the GHZ-star workload with seed 7 at level 2 chooses qubits 136, 141, 142,
  143 and 144, with 7 two-qubit gates; seed 9 chooses others.
- **Options pinned.** On the fixture, `include_fractional_gates` and `filter_faulty` give the
  same target (the fixture has no fractional gate and no non-operational gate or qubit). On
  copies built in the test, an added `rzz` is dropped and a `cz` marked `operational=0` is
  filtered. A static circuit compiles to the same OpenQASM 3 with and without
  `translation_method="ibm_dynamic_circuits"` (GHZ-star and Bell, seeds 7 and 9). A target
  rebuilt from `fake_fez`'s own payloads, through `to_jsonable` and `from_jsonable`, gives the
  same OpenQASM 3 and layout as `qivot run`'s compilation for `fake_fez` (seeds 1, 7, 9, 42).
- **What is recorded.** `FootprintCompilationSource` keeps the workload source, the compile
  configuration and seed source, the package versions, the target builder with its options and
  the stages not applied, and of the transpiled circuit its OpenQASM 3 SHA-256, depth,
  two-qubit gate count and operation counts, not its text. `age_report_id` hashes this source
  without the workload's local path, so the same file gives the same ID wherever it is.
- **Without configuration** nothing is compiled: `transpiled` is null, the reason is the one of
  section 7, and the compilation note is absent, since no qubits were chosen. The workload is
  still loaded, so a workload that does not load exits 2 either way.
- **Dynamic circuits** compile (control flow is kept in the target) and get the footprint's
  `unsupported_dynamic` status with its reason; the compilation line then says "no footprint"
  instead of a qubit list and a gate count, which would count top-level gates only.
- **The chosen seed** is drawn with `secrets.randbelow(2**31)` and also printed on stderr, so
  it is visible with `--json`.
- **The run form is unchanged.** Its JSON, its `age_report_id` and its goldens are unchanged;
  the shared parts of the report were moved into helpers used by both sources.

### M1.6d live check (2026-12-25, run by the user on their own store)

Run on the branch `feat/m1.6d-preflight` after `a48d312`, before the hint revision of amendment
f item 7 (`3b4148c`); every command gave `--history-days 7`, so the hint was not printed
either way. Installed `qiskit` 2.6.3 and `qiskit-ibm-runtime` 0.50.1. Not run with `--verbose`.

- Workload `examples/ghz_star.py` (entrypoint `build`, optimization level 2) against snapshot
  `01M53VD2ZQWXPP8FZYKN4SJEEE` (`ibm_fez`, calibrated 2026-10-17 02:18:24Z, one live capture),
  `--as-of 2026-10-19T00:00:00Z`, `--history-days 7`. All three reports: status `complete`,
  capture to as-of 45.4 h, and "compiled offline and not executed" with the compilation note
  ("Nothing was executed", the translation stage plugin `ibm_dynamic_circuits` not applied).
- The store's SHA-256 was `9be8d4bd12e9cfac29b3e5f66ab94dcb38ff557ec665becfa790246c6e205b1b`
  before and after the commands, the same as at the M1.6b and M1.6c live checks.
- The two seed 7 `--json` outputs were byte-identical (file SHA-256
  `f5d49473e33261bbf8ae0f20d5a39b89ace7341d16ca167043bd75741897021c`; `age_report_id`
  `sha256:08bb3f372854a375582d83907b8d57a66c4d9813e17b0f5b68e01ea73760ce1c`, transpiled
  OpenQASM 3 SHA-256 `da99ffa2406fb732635e57a94ee9431eaf242922feadf6bc2fe194c72c1f4373`).

  | Transpiler seed | Source | Qubits chosen | Two-qubit gates | Distinct `cz` pairs | Excluded entries |
  |---|---|---|---|---|---|
  | 7 | given | 136, 141, 142, 143, 144 | 7 | 5 | 31 |
  | 9 | given | 140, 141, 142, 143, 144 | 10 | 5 | 29 |
  | 386167630 | chosen, printed on stderr and in the note | 136, 141, 142, 143, 144 | 7 | 4 | 28 |

  The chosen seed picked the same qubits as seed 7 with a different routing (four distinct
  `cz` pairs); seed 9 picked qubit 140 in place of 136.
- Stored history (window 2026-10-12 00:00:00Z to 2026-10-19 00:00:00Z): 143 snapshots read,
  calibrated 2026-10-12 00:36:37Z to 2026-10-18 23:41:06Z, median gap 1.0 h, largest gap
  16.4 h (`history_snapshot_set`
  `sha256:7abda3d16fa423ca612071492bc9ffe7c91adccd94e3b249749e8c8d54d0a864` for seed 7).
  Range of the series' median stored intervals, each an upper bound, the same for all three
  seeds: `cz` `gate_error` 24.9 h (5 of 5; 4 of 4 for the chosen seed), `sx` `gate_error`
  24.6 h to 24.7 h, qubit `T1` and `T2` 24.5 h, `init_error` 1.7 h to 2.7 h (4 of 5),
  `prob_meas0_prep1`, `prob_meas1_prep0` and `readout_error` 1.5 h (5 of 5 each). These are
  the M1.6c live check's 7-day figures, as expected for the same snapshots and qubits.
- The oldest value in all three reports was `init_error` on qubit 141, 6.5 days at capture and
  8.4 days as of, as in the earlier checks.

No calibration value is recorded here: only IDs, seeds, qubits, counts, dates, ages,
intervals and hashes.

## Decisions of 2026-12-25

The user accepted this ADR on 2026-12-25 and answered the thirteen open questions of the
proposal. The decision sections above are amended in place; this section records the answers.

| # | Question | Answer |
|---|---|---|
| 1 | Sub-step order | Intervals (M1.6c) before pre-flight (M1.6d); the success estimate is M1.6e. |
| 2 | Command name | `qivot snapshot ages`. |
| 3 | Deny-list or allow-list | An explicit exclusion list (deny-list), with parameter names always shown. |
| 4 | Exclude `readout_length` and every `gate_length` | Yes. |
| 5 | Minimum history | 4 distinct dates, fixed for the method version, not a user option. |
| 6 | History scope | Every stored snapshot of the device, live and lookup, up to `as_of`, with the coverage and the set hash shown. |
| 7 | Age at the document stamp | No. |
| 8 | Snapshot argument | Required. |
| 9 | Mismatch flag | No flag; amendment b. |
| 10 | Pre-flight seed | Amendment c. |
| 11 | Pre-flight target options | `include_fractional_gates=False` and `filter_faulty=True`, checked against the installed version in M1.6d. |
| 12 | New identifier prefix | `qivot.` for new identifiers; every existing `qci.` identifier stays. |
| 13 | Live check | Yes, run by the user inside each implementation step. |

Amendment e was added on 2026-12-25 with the M1.6c step, before its code. Amendment f was added on
2026-12-25 with the M1.6d step, before its code.

Amendments:

- **a. Intervals are upper bounds (M1.6c, section 3).** Intervals are gaps between distinct
  measurement dates seen in the user's stored snapshots. Re-measurements between captures can
  be missed, so each interval is labeled as an upper bound on the provider's interval, and the
  number of dates and the spacing of the stored snapshots are shown beside it. An interval is
  never presented as the provider's cadence.
- **b. No mismatch flag (sections 5 and 6).** `--allow-footprint-backend-mismatch` is not
  offered. A fake-to-device pair is accepted automatically when it is in the adapter's
  explicit mapping used by `qivot snapshot compare-run` (`FAKE_DEVICE_SOURCES`, with the
  recorded-device check), with a note that the footprint came from the fake's layout. Any
  other mismatch is refused. Mapped pairs keep the presence check: every footprint qubit and
  gate must exist in the device snapshot's configuration; any missing one is named and
  reported as missing, never dropped silently. If the snapshot has no configuration (a
  historical lookup), the report says that presence could not be checked.
- **c. Pre-flight seed and defaults (section 7).** Without a transpiler seed, Qivot chooses
  one, uses it and prints it. Pre-flight uses the same default transpiler settings as
  `qivot run`.
- **d. Release 0.1.0 is frozen.** Its release content is commit `d7fe531` and the two files
  recorded in `~/qivot-release/0.1.0/`. R1d uploads those exact files and tags `d7fe531`,
  whatever `main` contains by then (`PLAN.md` R1d and ADR 0009 section 8, dated
  clarification). The version on `main` is `0.2.0.dev0`, and `CHANGELOG.md` keeps an
  Unreleased section.
- **e. History window (M1.6c, section 3; added 2026-12-25 with the M1.6c step).**
  `--history-days N`, a positive whole number, limits the history to snapshots whose
  `calibrated_at` is within N days before `as_of`. The default is all stored history. The
  window used is always shown, in text and JSON. Reason: a store can mix dense and sparse
  sampling, and the median interval then mostly reflects how often snapshots were stored.
  Tested with a synthetic store that mixes hourly and 5-day snapshots.
- **f. Pre-flight target and output (M1.6d, section 7; added 2026-12-25 with the M1.6d step).**
  1. IBM's runtime backends name the translation stage plugin `ibm_dynamic_circuits`;
     compiling against a bare target does not use it. The pre-flight keeps the plain target,
     matching `qivot run` on a fake backend, and states in the compilation note and in
     `footprint_source` that this provider-specific stage was not applied. A test checks that
     a static circuit gives the same transpiled QASM 3 with and without the plugin, so that a
     future difference is noticed.
  2. On the committed fixture, `include_fractional_gates` and `filter_faulty` change nothing.
     They are tested on modified copies built in the test: one with an added fractional gate
     (`rzz`), and one with a `cz` marked `operational=0`. The fixture is not changed.
  3. An equivalence test: for a fake backend, a target rebuilt from its own configuration and
     properties gives the same transpiled QASM 3 as compiling with the backend, for several
     seeds.
  4. The default text puts the chosen qubits, the two-qubit gate count, the transpiler seed and
     the optimization level right after the "Oldest" line, and says plainly that nothing was
     executed and that another seed can choose other qubits.
  5. `--history-days` and `--as-of` work the same way with `--workload`.
  6. A dynamic circuit gives the existing unsupported status with its reason, not an error.
     This needs `include_control_flow=True`, the converter's default, now fixed in the adapter.
  7. The uneven-spacing hint (M1.6c Findings) is shown only when the report has at least one
     parameter group with history (a group whose stored history was read). Revised after the
     M1.6d live check (user decision, 2026-12-25): it is shown only when the summary table shows
     at least one stored interval, that is, a group with at least one series of 4 or more
     distinct dates.

Interpretations made when accepting, stated so they can be corrected:

- "Refused" means a printed report with `status="not_applicable"`, a reason naming both
  backends and no entries, exit 0, as the exit-code rule of section 6 gives 0 for any
  printed report.
- A missing resource on a mapped pair keeps the rule of section 5: `not_applicable`, every
  missing resource listed, no ages for the others.
- A run whose backend name equals the snapshot's needs no presence check, as its footprint
  was compiled for that device.
