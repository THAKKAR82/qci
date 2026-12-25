# ADR 0005: Live calibration snapshots

> Formerly QCI: written when Qivot was called QCI, so the distribution, commands, module paths and `QCI_HOME` named here use the former names (ADR 0010).

- **Status:** Accepted (2026-10-09), with four amendments: unit mismatch in snapshot
  comparison (section 7, D20), fixture format (section 5), cross-backend footprints
  (section 7), and a manual check of historical capture (Findings, M1.3b).
- **Date:** 2026-10-04 (proposed), 2026-10-09 (accepted)
- **Resolves:** D19 in `PLAN.md`.

## Context

M1.3 adds evidence of calibration change over time for a fixed footprint, at zero QPU cost. QCI
reads published calibration from IBM hardware and executes nothing. Today QCI holds calibration
only inside runs (`Run.backend_snapshot`), and every run so far uses a fake backend, whose
calibration is frozen (`source=static_fake`).

Constraints:

- Runs are immutable and separate from snapshots (ADR 0003). A snapshot is not a run.
- New storage must not assume integer qubit indices or IBM-shaped data (ADR 0006).
- Tests use no network and no credentials (CLAUDE.md rule 6).
- Existing `qci compare` output must stay byte-identical.
- No scheduler, daemon or polling loop. Each capture is one explicit command run by the user.

## Findings from the installed qiskit-ibm-runtime

The findings below come from the installed package source, version 0.50.0, at
`.venv/lib/python3.13/site-packages/qiskit_ibm_runtime/`. They are not from memory or online
documentation.

### Historical calibration by datetime

`ibm_backend.py`, line 325, class `IBMBackend`:

```python
def properties(
    self, refresh: bool = False, datetime: python_datetime | None = None
) -> BackendProperties | None:
```

The docstring says that with `datetime` the method returns the properties "whose timestamp is
closest to, but older than, the specified `datetime`". The same docstring also lists
`NotImplementedError: If datetime is specified when IBM Quantum Compute is used.` The code path
is:

- `ibm_backend.py:325`: `IBMBackend.properties` converts `datetime` to UTC and calls
  `self._api_client.backend_properties(self.name, datetime=datetime, calibration_id=...)`.
  It does not cache the result for a `datetime` request.
- `api/clients/runtime.py:301`: `backend_properties(self, backend_name: str, datetime:
  python_datetime | None = None, calibration_id: str | None = None) -> dict[str, Any]`. Its
  docstring also lists `NotImplementedError: If datetime is specified.`, but the body only
  forwards the call.
- `api/rest/cloud_backend.py:62`: `properties(self, datetime: python_datetime | None = None,
  calibration_id: str | None = None) -> dict[str, Any]`. It sends
  `params["updated_before"] = datetime.isoformat()` with a GET to the backend's `properties`
  endpoint.

`ibm_backend.py:301`, `target_history(self, datetime: python_datetime | None = None) ->
Target`, builds a `Target` from the same call. `ibm_backend.py:536`,
`IBMRetiredBackend.properties`, always returns `None`.

**Conclusion: historical calibration is not confirmed.** The client forwards a datetime as the
`updated_before` query parameter and raises nothing. Two docstrings say the feature is not
implemented, though. Whether the server honors `updated_before` cannot be checked offline, and
this step makes no network calls. QCI therefore designs for **forward-only capture**: history
is the set of snapshots the user has captured, starting at the first capture. QCI never
requests a past datetime and never backfills. Adding historical capture needs a new ADR, backed
by a recorded server response that shows the parameter is honored.

#### Server behavior (to be recorded in M1.3b)

M1.3b's manual live verification makes exactly one attempt at a historical request, and records
the result here. Capture stays forward-only whatever the result. The result only informs a
future decision.

The user runs, once, with their saved account:

```python
from datetime import UTC, datetime, timedelta

from qiskit_ibm_runtime import QiskitRuntimeService

backend = QiskitRuntimeService(name="default-ibm-quantum-platform").backend("<ibm_backend>")
now = backend.properties(refresh=True)
at = datetime.now(UTC) - timedelta(hours=24)
try:
    past = backend.properties(datetime=at)
except Exception as exc:  # recorded, not handled
    print("raises:", type(exc).__name__)
else:
    print("now:", now.last_update_date if now else None)
    print("past:", past.last_update_date if past else None)
    print("same payload:", (now.to_dict() if now else None) == (past.to_dict() if past else None))
```

It prints only dates, a boolean and an exception type, never account data or error text. The
result is one of:

- **honored:** a payload different from now's, with `last_update_date` at or before `at`;
- **ignored:** the same payload as now's, while now's `last_update_date` is later than `at`;
- **raises:** an exception, recorded by type;
- **inconclusive:** the same payload, but now's `last_update_date` is itself before `at`. No
  calibration was published in the last 24 hours, so the two cases cannot be told apart. The
  result is recorded as inconclusive, not repeated in a loop.

Result: **honored (single observation).** Backend `ibm_fez`, attempted 2026-10-10 (UTC), run
by the user with `scripts/check_historical_calibration.py` minutes after the fixture capture.
Output: `requested_before: 2026-10-09T01:15:31.662478+00:00`, `now_last_update:
2026-10-10T00:58:58+00:00`, `past_last_update: 2026-10-09T00:55:18+00:00`, `match: no`. The
server returned a different payload whose `last_update_date` is before the requested time, so
`updated_before` appears to be honored despite the two client docstrings. This is one
observation on one device. Capture stays forward-only. Relying on backfill is open as D21 in
`PLAN.md`.

Note on the dates: the fixture captured at 2026-10-10T01:12:12Z has `last_update_date`
2026-10-10T00:19:17Z, while this check, run minutes later, read 2026-10-10T00:58:58Z as the
current value. Both are the same field (the properties document's top-level
`last_update_date`, parsed by the client without computation) read from two server responses,
so the server published a newer properties document between the two requests. Its
`last_update_date` was earlier than the capture time, so publication can lag the stamped date.

### Account resolution

`qiskit_runtime_service.py:209`, `QiskitRuntimeService.__init__(self, channel=None, token=None,
url=None, filename=None, name=None, instance=None, ...)`. In `accounts/management.py`,
`AccountManager.get(filename=None, name=None, channel=None)` documents this resolution order:

1. If `name` is given, read that saved account from the account file.
2. Otherwise, if environment variables define an account, use them.
3. Otherwise, use the default saved account.

`management.py:35` defines `_DEFAULT_ACCOUNT_NAME_IBM_QUANTUM_PLATFORM =
"default-ibm-quantum-platform"`. **Passing `name` is therefore the only way to make the client
use a saved account and never environment variables.**

### Payload transformations in the client

`utils/backend_decoder.py`:

- `properties_from_server_data` parses every date string and then calls `utc_to_local_all`
  (`utils/converters.py:69`). That function converts every `datetime` to the **local timezone
  of the capturing machine**. The same calibration captured on two machines would therefore
  serialize differently.
- `filter_raw_configuration` removes fractional gates (`rx`, `rzz`) from the configuration's
  `basis_gates`, `gates` and `supported_instructions` unless `use_fractional_gates=True`.
- `properties_from_server_data` filters `properties["gates"]` by the entry's `name` key. In
  stored payloads that key holds entry names such as `id0` or `cz12_13`, not gate names, so as
  written the filter appears to keep these entries. QCI does not depend on either behavior. It
  records the `use_fractional_gates` value it passed and stores whatever the client returns.

## Decision

### 1. Storage: an insert-only snapshot store, separate from runs

Snapshots live in the same SQLite file as runs (`$QCI_HOME/qci.db`), but in their own tables,
owned by a new `SqliteSnapshotRepository`. `SqliteRunRepository` and the `runs` table do not
change. The snapshot tables record their own version under a separate `schema_meta` key,
`snapshot_db_schema = 1`, so `DB_SCHEMA_VERSION` for runs stays 1.

```
calibration_snapshots              one row per distinct content
  snapshot_id      TEXT PK         ULID, from qci.core.ids
  content_hash     TEXT UNIQUE     sha256 over canonical JSON of the hashed content (below)
  schema_version   INTEGER         snapshot record schema, 1
  provider         TEXT            "qiskit_ibm"
  backend_name     TEXT            e.g. "ibm_fez"
  source           TEXT            "live_calibration" (existing SnapshotSource)
  first_captured_at TEXT           captured_at of the capture that created the row
  calibrated_at    TEXT NULL       provider's last_update_date, in UTC
  record_json      TEXT            the full CalibrationSnapshot record, including provider_raw
  index (provider, backend_name, first_captured_at)

snapshot_captures                  one row per capture command that succeeded
  capture_id       TEXT PK         ULID
  snapshot_id      TEXT            the snapshot this capture returned (new or existing)
  captured_at      TEXT            when QCI read the data, UTC
  index (snapshot_id), index (captured_at)

calibration_measurements           the generic projection of a snapshot (ADR 0006)
  snapshot_id      TEXT
  seq              INTEGER         position in extraction order; PK (snapshot_id, seq)
  resource_kind    TEXT            adapter-defined label, opaque to core
  resource         TEXT            adapter-defined identifier, opaque to core
  parameter        TEXT
  value_real       REAL NULL       numeric value
  value_text       TEXT NULL       non-numeric value
  unit             TEXT NULL
  measured_at      TEXT NULL       provider timestamp for this value, UTC; null if not reported
  index (resource, parameter)
```

- **Insert-only.** The repository has `save`, `get`, `get_by_hash`, `list` and
  `measurements(snapshot_id)`. It has no update and no delete.
- **Deduplication by content hash.** If a capture returns content whose hash already exists, no
  new snapshot is written. Only a `snapshot_captures` row is added. The capture log is the
  history: it records that the same calibration was still published at a later time.
- **Hashed content.** The hash covers `{provider, backend_name, use_fractional_gates,
  provider_raw}` after redaction (section 4) and UTC normalization (section 6). It excludes
  `captured_at` and the QCI environment. If the configuration payload carries a field that
  changes on every request, deduplication never triggers. That costs storage, never
  correctness.
- **Measurements are a projection, written once.** The adapter extracts the rows at capture
  time, and they are inserted in the same transaction as the snapshot. Duplicate entries in a
  provider payload are kept as separate rows, which is why the key is `seq` and not
  `(resource, parameter)`. The raw payload stays in `record_json` as the evidence. The
  extraction method and version are stored in the record. A later extractor version never
  rewrites old rows.
- **Unavailable is null.** A value the provider reported but that cannot be represented, such
  as a non-finite float or a complex number, is stored with `value_real` and `value_text` both
  null. A parameter the provider did not report has no row. Neither case is ever stored as 0.

### 2. Domain model (provider-neutral, `qci/domain/snapshot.py`)

```python
class Measurement(DomainModel):
    resource_kind: str  # adapter-defined; not the physical-level ResourceKind enum
    resource: str  # adapter-defined; core never parses it
    parameter: str
    value: float | str | None  # None = unavailable, never 0
    unit: str | None = None
    measured_at: AwareDatetime | None = None


class CalibrationSnapshot(DomainModel):
    schema_version: Literal[1] = 1
    snapshot_id: str
    content_hash: str
    provider: str
    backend_name: str
    backend_version: str | None
    source: SnapshotSource  # LIVE_CALIBRATION for captures
    captured_at: AwareDatetime  # first capture
    calibrated_at: AwareDatetime | None
    capture_options: dict[str, JsonValue]  # e.g. {"use_fractional_gates": false}
    extraction_method: str  # measurement extractor, e.g. "qiskit_ibm.properties"
    extraction_method_version: str
    redactions: list[str]  # JSON paths the redactor replaced; values never kept
    environment: dict[str, str]  # versions of qci, qiskit, qiskit-ibm-runtime only
    provider_raw: dict[str, JsonValue]  # {"properties": ..., "configuration": ...}
```

The record carries no git provenance, hostname, user path, account name, token or instance.
Measurements are stored in their table and are not repeated in `record_json`.

#### Non-qubit resources without a schema change (ADR 0006)

Core and storage treat `resource_kind` and `resource` as opaque strings. Only the adapter
that wrote them, and that adapter's `CalibrationReader`, interpret them. IBM rows, a neutral-atom
site and a logical error-correction patch are therefore all rows in the same table:

| resource_kind | resource | parameter | value_real | value_text | unit | measured_at |
|---|---|---|---|---|---|---|
| `qubit` | `qubit/3` | `T1` | 182.4 | | `us` | 2026-10-04T06:12:00Z |
| `gate` | `gate/cz/3,4` | `gate_error` | 0.0031 | | | 2026-10-04T06:40:00Z |
| `general` | `general` | `jq_6272` | 0.0020 | | `GHz` | 2026-10-04T06:12:00Z |
| `site` | `site/zone=entangling/row=3/col=7` | `occupancy_probability` | 0.991 | | | 2026-11-02T09:00:00Z |
| `site` | `site/zone=entangling/row=3/col=7` | `trap_frequency` | 92.0 | | `kHz` | 2026-11-02T09:00:00Z |
| `site_pair` | `site_pair/(3,7)-(3,8)` | `cz_fidelity` | 0.995 | | | 2026-11-02T09:00:00Z |
| `logical_patch` | `patch/L0` | `logical_error_per_round` | 0.0012 | | | 2027-01-15T12:00:00Z |
| `logical_patch` | `patch/L0` | `decoder` | | `pymatching-2.2` | | |
| `logical_patch` | `patch/L0` | `code_distance` | 7 | | | |

The neutral-atom and logical rows are illustrative. No such adapter exists. Under ADR 0006
decision 3, the code, distance and decoder of a logical patch will become a provenance layer
once an encoding layer exists. Until then, they are only measurements an adapter chose to
report. Adding these kinds needs a new adapter and its reader, and no change to the tables or
to `Measurement`.

**Limit.** Storage is level-neutral. Comparison is not, yet: `PhysicalFootprint`,
`FootprintCalibration` and `CalibrationReader.select` are physical-level types keyed by integer
qubits (ADR 0006, Consequences). M1.3c compares IBM snapshots only. Comparing non-qubit
resources needs a footprint generalization through a future schema bump.

### 3. Command surface

```
qci snapshot capture --backend NAME [--account ACCOUNT]                     (M1.3b)
qci snapshots [--backend NAME] [--limit N]                                  (M1.3b)
qci snapshot show SNAPSHOT_ID [--json]                                      (M1.3b)
qci snapshot export SNAPSHOT_ID --fixture PATH                              (M1.3b, developer)
qci snapshot compare BASELINE_ID CANDIDATE_ID --footprint-run RUN_ID
    [--allow-footprint-backend-mismatch] [--json]                           (M1.3c)
```

- `capture` is the only command that touches the network. It runs once and exits: no
  scheduling, retries, polling or background process. If the user wants a series, they run
  the command again.
- `capture` prints the snapshot ID, whether the content was new or identical to an existing
  snapshot, `calibrated_at`, and the measurement count. It exits 0. On any error it persists
  nothing, prints a sanitized message (section 4) and exits 1. Snapshots are not runs, so rule
  4's failed-run record does not apply.
- `capture` rejects fake backends (`fake_*`) and simulators with exit code 2. A static fake
  must never be stored as `live_calibration`.
- `snapshots` lists `snapshot_id`, backend, `calibrated_at`, first and last capture time, and
  capture count, newest first.
- `snapshot export --fixture` writes a sanitized test fixture (section 5). It is offline.
- `snapshot compare` is defined in section 7.

**Wiring.** A new port, `CalibrationSource`, lives in `qci/core/ports.py`:
`capture(backend_name: str) -> CapturedCalibration`. It returns the redacted raw payload, the
measurements and the capture options. The IBM implementation lives in
`qci/adapters/qiskit_ibm/live.py` and imports `qiskit_ibm_runtime` lazily. A
`SnapshotService` in `qci/services/` hashes the payload, deduplicates, assigns IDs and saves.
The service depends only on the port, so tests pass a stub source built from the committed
fixture.

**Implementation notes (M1.3b).** The repository's listing method is `list_snapshots`, since a
method named `list` shadows the builtin inside the class body; it also has a read-only
`captures(snapshot_id)`, used by export. `snapshot export` takes `--account` (default
`default-ibm-quantum-platform`) for the exact-match scan in section 5. While the client runs,
capture calls `logging.disable(CRITICAL)` and restores the previous level afterwards, because
client log messages interpolate instance names and CRNs and reach the client's own stderr
handler. The content hash covers `capture_options`, which is exactly
`{"use_fractional_gates": false}`.

### 4. Credentials

- **Saved account only.** QCI builds the client as `QiskitRuntimeService(name=ACCOUNT)`, where
  `ACCOUNT` defaults to `"default-ibm-quantum-platform"`. QCI always passes `name`, so the
  client never falls back to environment variables (see Findings). QCI never passes `token`,
  `url`, `instance` or `filename`, and offers no CLI option or environment variable for them.
  The user saves the account beforehand with Qiskit's own `save_account`. QCI never reads the
  account file itself.
- **Never stored.** The snapshot record, measurements, capture log, CLI output and test
  fixtures never contain a token, API key, account ID, instance identifier or CRN, or the
  account name. The backend is opened with `service.backend(NAME)`, without `instance`. The
  stored payload is only `backend.properties(refresh=True)` and `backend.configuration()`,
  converted with `to_jsonable` and then redacted.
- **Redaction at capture time** (`qci/adapters/qiskit_ibm/redact.py`, `redact_payload`). The
  function walks the converted payload and replaces values with
  `{"$redacted": "<rule>"}`, recording each replaced JSON path in `redactions`:
  - (a) the value of any mapping key, matched case-insensitively, in: `token`, `api_key`,
    `apikey`, `access_token`, `refresh_token`, `authorization`, `password`, `secret`,
    `instance`, `instance_id`, `crn`, `account`, `account_id`, `iam_id`, `user_id`, `email`,
    `hub`, `group`, `project`, `url`, `endpoint`, `proxies`;
  - (b) any string value, under any key, that contains `crn:`, starts with `Bearer `, has the
    JWT shape `eyJ…\.…\.…`, looks like an email address, or is a URL with user-info or a query
    string.

  The tag makes the removal explicit. It leaves a structural marker, not the value. The
  `CalibrationReader` already treats any tagged mapping as unavailable. Redaction is
  idempotent, so redacting an already-redacted payload changes nothing. Rule 3 ("keep raw
  data") yields here, but only for these values.
- **Errors and logs.** Capture errors pass through `sanitize_error_message`. In M1.3b that
  function gains CRN, bearer-token and JWT redaction alongside its existing URL-credential
  stripping. QCI writes no log files and configures no logging handlers, so library log
  records never reach storage.
- **Tests.** Tests never construct `QiskitRuntimeService`. The live adapter takes a
  `service_factory` callable, and tests inject a stub. A guard test monkeypatches
  `qiskit_ibm_runtime.QiskitRuntimeService` to raise if any test constructs it. Sentinel
  strings stand in for every credential (section 5).

### 5. Fixture: one real capture, sanitized and committed

1. The user runs this once, manually, with a throwaway store:
   ```bash
   export QCI_HOME=$(mktemp -d)
   qci snapshot capture --backend <ibm_backend>
   qci snapshot export <SNAPSHOT_ID> --fixture tests/fixtures/snapshots/<ibm_backend>.json
   ```
2. `export --fixture` applies `redact_payload` again and writes the full `CalibrationSnapshot`
   record plus its measurements. It replaces `snapshot_id` and `capture_id` with fixed
   placeholders. The file is plain UTF-8 JSON, written as
   `json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + "\n"`. It is never
   compressed, so the sanitization can be reviewed line by line in the diff. Before writing,
   it scans the serialized output for exact matches of the active saved account's token,
   instance and URL, which it reads through the client's own `AccountManager.get(name=...)`.
   These values are held in memory for the scan only, and are never printed or written.
   **It aborts and writes nothing on a match.** An exact match outside the redaction rules
   means the rules are incomplete. That must be fixed in code, not by hand-editing the
   fixture.
3. The user reviews `git diff` of the fixture and commits it with a message that names the
   backend and `calibrated_at`. The full payload is kept, not trimmed. A trimmed payload would
   no longer be a real capture, and the real gate-name and parameter differences are what the
   fixture is there to cover.

**What sanitization removes.** It removes exactly the values matched by rules (a) and (b) in
section 4, plus the two local IDs (`snapshot_id`, `capture_id`). It removes nothing else.
Calibration values, dates, gate names, qubit indices, `backend_name` and `backend_version`
stay. They are public device data.

**How tests prove it** (M1.3b):

- `test_fixture_has_no_credential_material`: walks every key and string in the committed
  fixture. It asserts that no rule (a) key holds anything but a `$redacted` tag, and that no
  string matches a rule (b) pattern.
- `test_fixture_redactions_match_tags`: asserts that the fixture's `redactions` list equals
  the set of paths holding a `$redacted` tag.
- `test_fixture_is_redaction_fixed_point`: asserts `redact_payload(fixture) == fixture`, so
  nothing in the committed file would be redacted by the current rules.
- `test_redaction_removes_sentinels`: builds a synthetic payload with a sentinel in every rule
  (a) key and every rule (b) pattern, nested in dicts and lists and inside gate parameters. It
  asserts that no sentinel substring occurs in the canonical JSON bytes of the output, that
  every replaced path is listed, and that the calibration subtrees are byte-identical before
  and after.
- `test_capture_persists_no_credentials`: runs `qci snapshot capture` through the CLI with a
  stub service whose account and backend objects carry sentinel token, instance and CRN
  values. It asserts that no sentinel occurs in the raw bytes of `qci.db`, in stdout or stderr,
  or in the `caplog` text.
- `test_fixture_is_plain_sorted_json`: asserts that the committed file's bytes equal
  `json.dumps(json.loads(text), sort_keys=True, indent=2, ensure_ascii=False) + "\n"`, and that
  it is not gzip (it does not start with the bytes `1f 8b`).
- `test_fixture_export_aborts_on_account_match`: plants a sentinel equal to the stub account's
  token under a key no rule covers. It asserts that the export exits non-zero and writes no
  file.

### 6. Real-device payloads versus fakes

These differences are already visible between installed fakes, or follow from the client code
cited above:

| Difference | Evidence | Handling |
|---|---|---|
| Two-qubit gate names differ: Heron devices report `cz`, plus `rzz` and `rx` when fractional gates are on; Eagle devices report `ecr`. | `FakeFez` gates: `cz, id, reset, rx, rz, rzz, sx, x`. `FakeSherbrooke`: `ecr, id, reset, rz, sx, x`. | The reader looks up the exact `(name, ordered qubits)`. An absent operation is `available=False` with the note "no calibration entry for this operation on these ordered qubits". |
| Qubit parameter sets differ. | `FakeFez` qubits lack `frequency` and `anharmonicity`, which `FakeSherbrooke` reports. | A parameter present on one side only is `status="unavailable"`, with a null value on the missing side. |
| A qubit's entry list can be empty or short on a real device. | Not verifiable offline. The fixture will show it if present. | An empty list is `available=False`. Missing parameters have no measurement row. |
| Non-finite or complex values. | `to_jsonable` tags them. | `_value` returns `None`, so the value is unavailable, never 0. |
| Dates are converted to the capturing machine's local timezone. | `utc_to_local_all`. | The adapter converts every `datetime` to UTC before `to_jsonable`. The instant is unchanged, and the local offset came from the client, not the provider. This also keeps content hashes stable across machines. |
| Fractional gates are filtered from the configuration by default. | `filter_raw_configuration`. | The capture passes `use_fractional_gates=False` explicitly and records it in `capture_options` and in the hash. |
| `properties()` can return `None`. | `IBMBackend.properties`. | The snapshot is stored with `properties: null`, no measurement rows and a note. The reader reports every resource as unavailable. |
| Pairwise `general` entries (`jq_*`, `zz_*`). | Both fakes. | Stored as measurements with `resource_kind="general"`. In comparison they stay excluded, as now (D14). |

**Observed in the committed `ibm_fez` capture (M1.3b, 2026-10-10).** Pinned by tests in
`tests/test_snapshot_fixtures.py`:

- Every CZ connection is listed in both directions: 352 ordered pairs (176 connections) in the
  `cz` entry's `coupling_map`, the top-level `coupling_map` and the properties `cz` entries,
  which all agree. No connection is listed in one direction only.
- The configuration has no `rx` or `rzz` gates (filtered), but the properties keep 156 `rx` and
  352 `rzz` entries, confirming that the client's properties filter does not match gate names.
- The properties have gate entries for `measure`, `measure_2`, `reset`, `reset_2`,
  `measure_reset` and `measure_reset_2`. `measure` reports `gate_error`, `gate_length` and
  `threshold`. The reader does not select these, because it reports `measure` as readout under
  the measured qubit. They are stored as measurement rows.
- Qubit parameter sets differ per qubit: `T2` on 155 of 156 qubits, `init_error` on 116.
  Unreported parameters have no row.
- `xslow` appears as a basis gate. There are no duplicate (gate, ordered qubits) entries.
- Some entries report `gate_error` exactly 1: 8 of 352 `cz` entries and 0 of 156 `measure`
  entries. Others with that value: 12 `rzz`, 1 each of `id`, `rx`, `sx`, `x` and `xslow`. No
  qubit error parameter is exactly 1. QCI stores the provider's value as given and does not
  interpret it.
- 50 parameter dates are later than the document's `last_update_date`, so `calibrated_at` is
  not the newest parameter date.

**Observed in the first live comparison (M1.3c, 2026-10-10).** Run by the user on their own
store: `qci snapshot compare 01M4HQ5J939C5ZCK43M51EX1CF 01M4HSD6AMXB4RWC1JSEHE6BYY
--footprint-run 01M4K9G88XK5DS4X23D7ZSH1T0 --allow-footprint-backend-mismatch`, two `ibm_fez`
captures scoped by a seeded GHZ-star run compiled for `fake_fez`. Checked against the stored
comparison JSON:

- The footprint has qubits 136, 141, 142, 143 and 144 and 5 `cz` operations on 4 physical
  connections: (142,141), (142,143), (143,136), (143,142), (143,144), where (142,143) and
  (143,142) are the same connection in both directions. Every footprint resource is present in
  both snapshots. No error-type value equals 1.
- Elapsed between captures: 2347 s. 5 of 65 parameters changed, all `sx` `gate_error`, and
  `sx` was re-measured between the captures (dates 2026-10-09 00:55 to 2026-10-10 01:48 UTC).
  The largest relative changes are `sx[142]` +70% and `sx[141]` -30%. IBM publishes no
  uncertainty for these estimates: each parameter carries only `name`, `value`, `unit` and
  `date`. So `changed` means only that the reported value changed (D27).
- 15 values were classified "re-measured, same value": `rz` `gate_error` and `gate_length`,
  and `sx` `gate_length`. `rz` entries report 0 for both and carry the document timestamp
  (`calibrated_at`, 2026-10-10 01:48:16 UTC) as their date. `rz` is a virtual gate on IBM
  hardware and is not physically measured, and `gate_length` is a configured duration. They
  were classified this way only from their changed dates (D24).
- The 45 values that were not re-measured ranged from about 1.3 h old (T2) to about 22.5 h
  old (`cz` `gate_error` and `gate_length`) at the later capture (D25).

**`CalibrationReader` reports these as unavailable, never zero.** M1.3c reuses
`IbmPropertiesCalibrationReader` unchanged. Its existing rules already cover every row of the
table: an absent qubit or empty entry list gives `available=False`, an absent or ambiguous gate
entry gives `available=False` with a note, and a tagged or missing value gives `value=None`.
`compare_hardware` then turns each of these into an `unavailable` entry and sets
`relevant_hardware_changed` to null. The measurement extractor and the reader share the same
parsing helpers (`_value`, `_date`, `_parameters` in `calibration.py`). A M1.3b test asserts
that, on the real fixture, every value the reader selects equals the matching measurement row.

### 7. Snapshot-to-snapshot comparison (M1.3c), reusing `compare_hardware`

`compare_hardware(baseline: Run, candidate: Run, ...)` uses only the two runs'
`backend_snapshot` and `backend.provider`. All of its comparison logic sits after the
"provider differs" and "footprint unusable" guards. The refactor is one extraction:

```python
# qci/compare/hardware.py
def compare_calibration(
    baseline_snapshot: BackendSnapshot,
    candidate_snapshot: BackendSnapshot,
    baseline_footprint: PhysicalFootprint,
    candidate_footprint: PhysicalFootprint,
    reader: CalibrationReader,
    notes: list[str],
    common: _SnapshotFields,  # the TypedDict compare_hardware already builds
    *,
    require_matching_units: bool = False,
) -> HardwareComparison:
    # The current body, from "shared_qubits = ..." to the final return, moved verbatim,
    # plus the unit check below when require_matching_units is True.
    ...
```

`compare_hardware` keeps its signature, its guards and its notes, and its last line becomes
`return compare_calibration(bs, cs, baseline_footprint, candidate_footprint, reader, notes,
common)`. It does not pass `require_matching_units`, so run comparison keeps the current
behavior and its output is unchanged. Nothing else in the module changes.

**Unit mismatch (`require_matching_units=True`, snapshot path only).** Today the shared core
takes the first non-null unit and never checks that the two units agree (D20). In the snapshot
path:

- The check applies to a parameter whose value is present on both sides. Units are compared as
  the reader returns them, where an empty unit is already `None`. Any inequality is a mismatch,
  including `None` against a unit.
- A mismatched parameter gets `status="not_comparable"`, keeps both raw values, and has
  `delta = None` and `unit = None`. Units are never converted.
- The reason names the resource, the parameter and both units, for example
  `qubit 3 T1: units differ (baseline us, candidate ns); not compared`. It is added to
  `HardwareComparison.reason`, which already exists. Adding a field to `ParameterComparison`
  or `HardwareComparison` would change run comparison JSON, so neither model gains a field.
  The `ParameterComparison.status` literal gains the value `"not_comparable"`, which the run
  path never produces.
- In the overall status, a mismatched parameter counts like an unavailable one. If another
  parameter has `changed`, the status is `changed` and `relevant_hardware_changed` is true.
  Otherwise the status is `partially_comparable` and `relevant_hardware_changed` is null.
- Date-change entries are not produced for a mismatched parameter.

`qci/compare/snapshots.py` adds `compare_snapshots(baseline, candidate, footprint, reader_for)`:

- It returns `not_comparable`, with a reason, unless both snapshots have the same `provider`
  and `backend_name`. Calibration of different devices is never presented as change of one
  device.
- It calls `compare_calibration` with `require_matching_units=True`.
- It builds a `BackendSnapshot` view of each `CalibrationSnapshot`: `source`, `captured_at`,
  `calibrated_at`, `provider_raw`, and `basis_gates` and `coupling_edges` from the stored
  configuration. It passes the same footprint on both sides, so `resources_identical` is true
  by construction. `global_snapshot_changed` compares content hashes.
- The footprint comes from a stored run, through the existing `footprint.py`. The run only
  selects which physical resources to read. It is never compared with a snapshot. The output
  records the footprint run ID and that run's backend name.
- **Footprint backend mismatch.** A mismatch means the footprint run's `backend.name` differs
  from the snapshots' `backend_name`, for example a run on `fake_fez` scoping `ibm_fez`
  snapshots.
  - Without `--allow-footprint-backend-mismatch`, a mismatch gives `not_comparable`, with a
    reason naming both backends and no parameter comparisons.
  - With the flag, the output always carries a note naming both backends, for example
    `footprint taken from run 01J... on fake_fez; snapshots are of ibm_fez`. In addition,
    every footprint resource must exist in both snapshots. If any is missing, the result is
    `not_comparable`, with a reason listing every missing resource per snapshot, and no
    parameter comparisons.
  - Presence is decided from each snapshot's stored configuration, by a new IBM adapter
    function, `missing_resources(snapshot, qubits, operations) -> list[str]`, in
    `adapters/qiskit_ibm/calibration.py`, behind a small new port, `SnapshotResourceIndex`.
    The reader class is not changed. A qubit is present if it is below `n_qubits`. An
    operation with a `gates` entry is present if that entry's `coupling_map` contains the
    exact ordered qubits. `measure`, `reset` and `delay` are present if the name is in
    `supported_instructions` and all their qubits are present. Anything else is missing. A
    snapshot without a configuration payload makes every resource missing.
  - Presence is about the device. Calibration can still be unavailable for a present
    resource, and that is reported as unavailable, as now.
  - **Considered, not adopted (M1.3b review, 2026-10-10):** treat a known-symmetric gate
    (`cz`, `rzz`) as present if either order of the pair is in its `coupling_map`, while
    calibration lookup stays exact-ordered, so a reversed pair would be present with
    unavailable calibration and never borrow the other direction's values. The strict
    exact-ordered rule stays, because the committed `ibm_fez` capture lists every CZ
    connection in both directions. Revisit if a device lists a symmetric gate in one
    direction only.
- Without a mismatch, no presence check runs. A missing resource is reported as unavailable by
  the reader, as now.
- It returns a new `SnapshotComparison` model: snapshot IDs, `calibrated_at` and
  `captured_at` of each, the footprint run ID and its backend, whether
  `allow_footprint_backend_mismatch` was set, the elapsed time between
  captures as a `calculated` value, and the `HardwareComparison` from `compare_calibration`.
  Like run comparisons, it is never persisted. It uses the same neutral vocabulary: deltas
  are candidate minus baseline, and the words in rule 8 do not appear.
- The rules of `qci.compare.v3` are unchanged. `ComparisonPolicy.version` and
  `ENGINE_VERSION` are not bumped, and `comparison_id` for run comparisons is not affected.
  The snapshot comparison has its own `snapshot_comparison_id` and method version,
  `qci.compare.snapshot.1`.

**Implementation notes (M1.3c).**

- `_SnapshotFields` is renamed `SnapshotFields`, since `compare/snapshots.py` builds one. The
  rest of `compare_hardware` is unchanged: it ends by calling `compare_calibration`.
- `compare_snapshots(baseline, candidate, footprint_run, support_for, *,
  allow_footprint_backend_mismatch)` takes the stored run and derives the footprint itself.
  `support_for(provider)` returns a `SnapshotComparisonSupport` (`core/ports.py`): the
  reader, a `SnapshotResourceIndex` and the provider's error-type parameter list. The index
  has `missing_resources` and `backend_snapshot`, which builds the `BackendSnapshot` view from
  the stored configuration, so IBM configuration parsing stays in the adapter.
- Order of exits: different provider or backend; footprint not available
  (`unsupported_dynamic` gives `not_comparable`, otherwise `unavailable`); footprint backend
  mismatch without the flag; no support for the provider (`unavailable`); with the flag,
  missing resources; then `compare_calibration`.
- Error-type parameters are an explicit list in the IBM adapter, `ERROR_PARAMETERS =
  ("gate_error", "readout_error", "init_error")`, matched by exact name. Values of exactly 1
  are read from each snapshot's own selection for the footprint, so a resource whose
  calibration is unavailable on the other side is still listed.
- `SnapshotComparison.unchanged_values` labels every `unchanged` parameter as
  `re_measured_same_value`, `not_re_measured` or `measurement_date_unavailable`. This applies
  to snapshot comparison only. Run comparison output is unchanged (D23).
- `snapshot_comparison_id` hashes both snapshot IDs, the footprint run ID, the mismatch flag
  and the method version.

**How existing outputs are guaranteed byte-identical.** M1.3c is two commits, in order:

1. **Golden files first, on unchanged code.** Add `tests/golden/compare/*.json`, generated by
   `CompareService.compare(...).model_dump_json(indent=2)` from fixed `conftest.physical_run`
   and `make_run` records (fixed IDs, timestamps and seeds, so the output is deterministic).
   Cover every `compare_hardware` exit: unchanged; changed on a used qubit and on a used gate;
   unused-qubit-only change; date-only change; different mapping (`partially_comparable`);
   missing relevant parameter; missing snapshot; dynamic footprint; unknown provider;
   cross-provider; plus one comparison with an observable. Add
   `tests/test_compare_golden.py`, which asserts that current output equals each file byte for
   byte. This commit must pass on unmodified `src/`.
2. **Then the refactor.** The second commit changes `src/` and leaves the golden files and
   their test untouched. The diff of `tests/golden/` between the two commits is empty, and the
   golden test passes after the refactor. The existing byte-identity CLI tests stay as they
   are.

## Acceptance criteria (approved 2026-10-09)

### M1.3b: capture and storage

- [ ] `qci/domain/snapshot.py` defines `Measurement` and `CalibrationSnapshot` as in section 2:
      frozen, `extra="forbid"`, with no provider SDK import (the architecture test covers the
      module).
- [ ] `CalibrationSource` port in `qci/core/ports.py`. `SqliteSnapshotRepository` with the
      three tables in section 1 and `snapshot_db_schema = 1`. It has `save`, `get`,
      `get_by_hash`, `list` and `measurements`, and no update or delete method. A test
      asserts that the class has no attribute named `update*` or `delete*`.
- [ ] An existing M0/M1 database opens unchanged. The `runs` table and `DB_SCHEMA_VERSION`
      are untouched, and the snapshot tables are created beside them.
- [ ] Capturing identical content twice creates one snapshot and two capture rows. Changed
      content creates a second snapshot. Content hashes do not depend on the local timezone:
      a test captures the same stub payload under two `TZ` settings and gets one snapshot.
- [ ] Measurements: one row per reported (resource, parameter). A non-finite or complex value
      is stored with both value columns null. An unreported parameter has no row. No
      unavailable value is stored as 0.
- [ ] A test stores rows with `resource_kind` values `site` and `logical_patch` through the
      repository, reads them back unchanged, and runs no migration.
- [ ] `qci snapshot capture --backend NAME [--account ACCOUNT]` constructs the client only as
      `QiskitRuntimeService(name=ACCOUNT)`. A test asserts the exact keyword arguments
      through the injected factory. It rejects `fake_*` names and simulators with exit code 2,
      and on any error persists nothing and exits 1.
- [ ] `qci snapshots`, `qci snapshot show ID [--json]` and
      `qci snapshot export ID --fixture PATH` work offline. `--json` output
      validates as `CalibrationSnapshot`.
- [ ] `redact_payload` and the six sanitization tests in section 5 exist and pass.
      `sanitize_error_message` redacts CRNs, bearer tokens and JWTs.
- [ ] One real sanitized capture is committed under `tests/fixtures/snapshots/` as plain
      JSON with sorted keys and 2-space indentation, not gzip, checked by
      `test_fixture_is_plain_sorted_json`. A test shows the reader and the measurement rows
      agree on every selected value.
- [ ] Manual live verification includes the single historical attempt in Findings,
      `properties(datetime=...)` for 24 hours earlier. The result (honored, ignored, raises or
      inconclusive), the backend and the date are recorded in this ADR's Findings. Capture
      stays forward-only regardless.
- [ ] No test constructs `QiskitRuntimeService`, enforced by a guard. No test opens a
      network connection.
- [ ] `docs/architecture.md` and `docs/data-model.md` describe the snapshot store, and README
      documents the capture command and the saved-account prerequisite.
- [ ] All gates pass.

### M1.3c: footprint-scoped snapshot-to-snapshot comparison

- [ ] The first commit adds golden compare JSON for every `compare_hardware` exit listed in
      section 7 and passes on unmodified `src/`.
- [ ] The second commit extracts `compare_calibration` and changes no golden file. Its golden
      test, and all existing compare tests, pass unchanged. `ComparisonPolicy.version`
      stays `qci.compare.v3` and `ENGINE_VERSION` stays `qci.compare.engine.4`.
- [ ] `qci snapshot compare BASE CAND --footprint-run RUN
      [--allow-footprint-backend-mismatch] [--json]` compares only the
      calibration of the run's physical footprint, using `IbmPropertiesCalibrationReader`
      unchanged.
- [ ] Snapshots from different providers or backends give `not_comparable` with a reason, and
      no parameter comparisons.
- [ ] `compare_calibration` takes `require_matching_units`, defaulting to `False`.
      `compare_hardware` does not pass it, and the golden files are unchanged. The snapshot
      path passes `True`.
- [ ] In the snapshot path, a parameter whose unit differs between the captures, including
      `None` against a unit, has `status="not_comparable"`, both raw values, `delta=None` and
      a reason in `HardwareComparison.reason` naming the resource, the parameter and both
      units. No unit is converted. With no other `changed` parameter, the status is
      `partially_comparable` and `relevant_hardware_changed` is null.
- [ ] A test feeds the same unit mismatch through run comparison and gets the current
      behavior: no `not_comparable` parameter and output identical to before.
- [ ] A footprint run whose backend name differs from the snapshots' gives `not_comparable`,
      with a reason naming both backends, unless `--allow-footprint-backend-mismatch` is set.
- [ ] With the flag, the output always has a note naming both backends. If any footprint
      resource is missing from either snapshot, the result is `not_comparable`, with a reason
      listing every missing resource, and no parameter comparisons. Tests cover a qubit at or
      above `n_qubits`, a two-qubit gate on an ordered pair not in its `coupling_map`, and a
      `measure` on a present qubit (present).
- [ ] Without a backend mismatch, no presence check runs, and a footprint qubit outside a
      snapshot's range is unavailable, as now.
- [ ] On the committed real fixture against a synthetic second snapshot derived from it:
      a changed footprint value gives `changed`, with delta = candidate minus baseline; a
      change outside the footprint sets only `global_snapshot_changed`; a removed parameter or
      a gate name absent from the payload gives `unavailable` and
      `relevant_hardware_changed = null`, never 0.
- [ ] Identical snapshots (same content hash) give `unchanged` and
      `global_snapshot_changed = false`.
- [ ] For the footprint's resources, the output lists every error-type parameter whose value
      is exactly 1, stated as the provider's value with no interpretation. Error-type
      parameters are an explicit, documented list in the IBM adapter: `gate_error`,
      `readout_error` and `init_error`. Names are never matched by substring, and an unlisted
      parameter is never listed.
- [ ] In snapshot comparison, when a parameter's value is unchanged between the two snapshots,
      the output distinguishes "re-measured, same value" (its measurement date changed) from
      "not re-measured" (same measurement date), and never presents the second as evidence of
      stability. Run comparison output is unchanged (D23).
- [ ] `--json` output is byte-identical across repeated invocations. The comparison is never
      persisted: the database bytes are unchanged after the command.
- [ ] Rendered and JSON output contain none of the rule 8 words.
- [ ] Docs updated, all gates pass, and the live capture is run manually by the user. No
      test performs one.

## Consequences

- **Good:** drift evidence for a footprint at no QPU cost, history by explicit repeated
  capture, and storage that admits non-qubit resources without a migration.
- **Good:** comparison reuses the existing reader and calibration logic through one
  extraction. Existing outputs are protected by golden files written before the refactor.
- **Cost:** raw payloads stay inline, which for a 156-qubit device is about 0.9 MB of compact
  JSON per distinct snapshot, plus about 6,650 measurement rows (measured on `ibm_fez`,
  2026-10-10). Deduplication limits growth, and M0.5 blobs remove the rest (D4).
- **Cost:** history is forward-only. Calibration published before the first capture is not
  available to QCI.
- **Cost:** the measurement projection duplicates data held in the raw payload. It exists for
  generic queries and future providers. M1.3c's comparison reads the raw payload through the
  reader, and a test keeps the two consistent.
- **Known gap (D20):** run comparison takes the first non-null unit and does not check that
  baseline and candidate units agree. Changing that is a comparison-rule change, so it waits
  for the next policy bump. Snapshot comparison checks units from the start, through
  `require_matching_units`.
- **Cost:** the fixture is stored uncompressed so its sanitization can be reviewed in diffs.
  The committed `ibm_fez` fixture is 3.6 MB of plain JSON (2-space indentation inflates the
  nested coupling maps), not several hundred KB as first estimated. The synthetic FakeFez
  fixture is generated per test session instead of committed.
- **Revisit when:** historical capture is confirmed against the server, a second provider
  arrives, or an encoding layer arrives (ADR 0006).
