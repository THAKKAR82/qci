# CLAUDE.md — working agreement for Qivot

Qivot is a vendor-neutral reliability layer for quantum computing. Its direction: every quantum
result should come with a record of how it was made, and the evidence to judge whether it can
be trusted. Today it provides records and comparisons, not proof that a result is correct, and
it does not choose devices (`docs/product.md`).
V1 is "Quantum CI": instrument quantum runs, persist immutable records, and compare them.
Read `PLAN.md` for the current milestone and `docs/architecture.md` before changing structure.

AGENTS.md adds Windows and environment notes for other agents; this file is authoritative. The
website in site/ is outside the product and its gates.

## Commands

```bash
python3.13 -m venv .venv && .venv/bin/pip install -e '.[ibm,dev]'
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/mypy --strict src tests scripts
MYPYPATH=src:experiments/repeated_sampling:experiments/calibration_history .venv/bin/mypy --strict experiments
.venv/bin/pytest -q
.venv/bin/qivot run examples/bell.py --backend fake_sherbrooke --seed 7
.venv/bin/qivot
.venv/bin/qivot browse
.venv/bin/qivot runs
.venv/bin/qivot show <RUN> [--json]
.venv/bin/qivot compare <BASELINE_RUN> <CANDIDATE_RUN> [--json] [--verbose] [--observable NAME=BITS,...]
.venv/bin/qivot where
.venv/bin/qivot doctor
.venv/bin/qivot snapshot capture --backend ibm_fez [--account NAME]
.venv/bin/qivot snapshot backfill --backend ibm_fez --days N [--step-hours H] [--max-requests M] [--pause S] [--account NAME]
.venv/bin/qivot snapshots [--backend NAME] [--limit N]
.venv/bin/qivot snapshot show <SNAPSHOT> [--json]
.venv/bin/qivot snapshot export <SNAPSHOT> --fixture PATH [--account NAME]
.venv/bin/qivot snapshot compare <BASELINE_SNAPSHOT> <CANDIDATE_SNAPSHOT> --footprint-run <RUN> [--allow-footprint-backend-mismatch] [--json] [--verbose]
.venv/bin/qivot snapshot compare-run <RUN> <SNAPSHOT> [--json] [--verbose]
.venv/bin/qivot snapshot ages <SNAPSHOT> --footprint-run <RUN> [--as-of TIME] [--history-days N] [--json] [--verbose]
.venv/bin/qivot snapshot ages <SNAPSHOT> --workload PATH [--entrypoint NAME] [--seed N] [--seed-transpiler N] [--optimization-level L] [--as-of TIME] [--history-days N] [--json] [--verbose]
.venv/bin/qivot check FILE [--as-of TIME] [--json] [--verbose]
```

`qivot` without arguments and `qivot browse` open the interactive command hub, which needs a
terminal (`browse` exits 1 without one); in a terminal, `qivot compare` without selectors
opens its run picker. The hub calls the commands above and adds no behavior of its own. Its
"Calibration ages" entry (main menu and per-snapshot menu, M1.6d-hub) runs `snapshot ages` for a
stored run or a workload file; its snapshot picker reads list items only, never `record_json`.

`<RUN>` and `<SNAPSHOT>` are selectors (ADR 0009, section 5): a full ID, a unique ID prefix of
8 or more characters, or `[BACKEND:]latest[~N]` (`BACKEND:` is required for snapshots, which
are ordered by `calibrated_at`). The three comparison commands and `snapshot ages` print a
summary; `--verbose` adds the full text. `snapshot ages` (ADR 0011) needs `--as-of` with an
explicit UTC offset for reproducible output; without it, ages are as of now. Its stored
intervals read every stored snapshot of the device up to the as-of time, or only the last
`--history-days N` days of them (amendment e). With `--workload` instead of `--footprint-run`
(pre-flight, ADR 0011 section 7), the footprint comes from one offline compilation against a
target built from the snapshot's stored configuration; nothing is executed or stored, and
without a transpiler seed Qivot chooses one and prints it. `run`, `snapshot capture`,
`snapshot backfill`, `snapshot export` and `snapshot ages --workload` need the `ibm` extra.
`qivot check FILE` (M2a, ADR 0013) evaluates the calibration checks written in a TOML file
(`qivot.checks.1`) against stored records, read-only and offline, with the snapshot of the
newest live capture at or before as-of and without measurement history. It exits 3 when a
condition is met, 0 when every check was evaluated and none is met, 4 when none is met and a
check could not be evaluated, 2 for an invalid file and 1 for a damaged store; Qivot sends no
notification.

The store is per user (`~/Library/Application Support/qivot/qci.db` on macOS; see ADR 0009,
section 3, for other platforms); `QIVOT_HOME` overrides it (`QCI_HOME` too, when `QIVOT_HOME`
is unset; ADR 0010), and `qivot where` prints the path in use. Stores from earlier versions
(`./.qci/qci.db` before R1, the R1b per-user `qci/qci.db`) are never moved: commands print a
note with the `QIVOT_HOME` setting that keeps using them. Snapshots live in the same file.
`qivot snapshot capture` and `qivot snapshot backfill` are the only commands that use the
network. Backfilled history is documents by provider stamp time, not what a user would have
seen at a given time. Backfilled data stays in the local store and is never committed,
exported as a fixture or redistributed (ADR 0008, D29).

## Non-negotiable rules

1. **Provider-neutral domain.** `qivot.domain` and `qivot.core` must never import `qiskit`,
   `qiskit_ibm_runtime`, `qiskit_aer`, or any other provider SDK. `tests/test_architecture.py`
   enforces this. Provider code lives only under `qivot/adapters/<provider>/`.
2. **Immutable runs.** Runs are inserted once and never updated or deleted. No update/delete
   methods on repositories. A schema change is a new `schema_version` plus an explicit upcast.
3. **Keep raw data.** Never drop provider-specific information just because the normalized
   model does not use it. Store it raw alongside normalized fields.
4. **Failures are data.** A run that fails after the workload loads is persisted with
   `status=failed`, the failing stage, and the error.
5. **Epistemic labels.** Every metric carries an `EvidenceKind` (measured, calculated,
   heuristic, statistical, model_prediction, causal_claim) plus `method` and `method_version`.
   Never present a heuristic as a causal claim.
6. **No network or credentials in tests.** Use IBM fake backends and seeded local simulation.
7. **Milestone discipline.** Only build what the current milestone in `PLAN.md` lists.
   No ML, routing, attribution, web UI, auth, billing, or cloud infrastructure yet.
8. **Compare reports differences only.** Comparisons are directional, baseline to candidate,
   and deltas are candidate minus baseline. Never use better, worse, regression, improvement,
   PASS or FAIL. Never compare calibration of different physical resources as a change of one
   resource. Missing calibration is null, never zero. Comparisons are never persisted.
   A `changed` result distribution means the observed empirical distributions differ, never
   that the underlying distribution changed or that the difference is significant. "Relevant
   hardware" means calibration of physical resources the workload used, never that a parameter
   is known to affect performance or caused a result change.
9. **Semantic comparison, not JSON diffing.** Each section is compared explicitly over
   normalized fields. Raw provider payloads are evidence inputs, never recursively diffed.

## Step workflow

Work is delivered in small, reviewed steps. For every step:

1. Read CLAUDE.md and PLAN.md first. Implement only the step named in the prompt.
2. Start from a clean tree on up-to-date `main`. Create the branch named in the prompt.
   "No network" in a step prompt means no IBM or other service calls; git fetch to stay
   current with main is allowed.
3. Before writing code, print a short design: files to touch, models and functions to add, and
   tests to add. If anything in PLAN.md is ambiguous, contradictory, or wrong given the actual
   code, stop and ask instead of guessing.
4. Write tests alongside code. Tests stay offline: no network and no credentials.
5. Run all gates and paste their real output:
   ```bash
   .venv/bin/ruff check .
   .venv/bin/ruff format --check .
   .venv/bin/mypy --strict src tests scripts
   MYPYPATH=src:experiments/repeated_sampling:experiments/calibration_history .venv/bin/mypy --strict experiments
   .venv/bin/pytest -q
   ```
   When a new experiment directory is added, append it to `MYPYPATH`. Scripts in `scripts/` are
   type-checked by the first mypy gate and never run by pytest.
   Also run the neutral-wording check over the lines the branch adds in `src/`, `docs/` and
   `README.md` (rule 8 words plus `significan`, `verdict`, `caus`, `degrad`), paste its output,
   and justify every hit in the report:
   ```bash
   git diff main...HEAD -U0 -- src docs README.md | grep -E '^\+' | grep -v '^+++' | grep -n -i -E 'better|worse|regress|improv|degrad|\bpass|fail|significan|verdict|caus' || echo "neutral-wording check: no hits"
   ```
   Paste this command's raw output verbatim in the report, never a summary of it, then justify
   each hit.
6. Experiment scripts must be committed before they generate runs, so experiment runs record
   git provenance with `dirty=false`.
7. Do not weaken, skip, xfail or delete an existing test to make a gate pass. If an existing
   test must change because a spec changed, say which test and why.
8. Commit on the branch with a conventional commit message. Every commit carries a
   `Signed-off-by:` line (Developer Certificate of Origin 1.1, `CONTRIBUTING.md`): use
   `git commit -s`, including for commits made through Claude Code. Never push, merge or
   rebase `main`.
9. Stop and print a report with exactly these headings: Summary / Files changed / Design
   decisions / Deviations from PLAN.md / Gate results / Manual verification commands / Open
   questions. Manual verification commands are run in zsh (the macOS default), so write them
   zsh-safe: no comment lines inside command blocks, and no loops that rely on word-splitting
   unquoted variables. Prefer explicit blocks with one command per line.
10. If a step's changes make any doc stale, update it within the step when the step's file
    restrictions allow. Otherwise, list it under Open questions. Prompt file restrictions take
    priority.
11. When a step's acceptance criteria are all met, update the PLAN.md header to name the step
    as done and the next sub-step as current, in the same branch.

Never start the next step without explicit approval.

## Conventions

- Python >= 3.12, fully typed, `mypy --strict` clean, Ruff for lint and format.
- Pydantic v2 domain models: `frozen=True`, `extra="forbid"`.
- Commands that only read (list, show, compare, export) open the store read-only (SQLite
  mode=ro) and never create or modify it.
- Ports are `typing.Protocol`s in `qivot/core/ports.py`; native SDK objects cross the service
  layer only as opaque `object` handles owned by the adapter.
- `openqasm3` is the vendor-neutral OpenQASM parser, not a provider SDK. It may be used outside
  adapters, but its AST handling must stay inside `qivot/compare/footprint.py` (ADR 0004).
- Changing comparison rules means bumping `ComparisonPolicy.version` (`qci.compare.v3`).
- Circuit/workload identity is **provisional** (see `docs/data-model.md`). Do not introduce a
  "canonical circuit ID" without an ADR.
- Record non-obvious architectural decisions as ADRs in `docs/adr/`.
- Execute on fake backends with `qiskit.primitives.BackendSamplerV2`, not the deprecated
  `qiskit_ibm_runtime.SamplerV2`. Never suppress a warning without understanding it.
- Provider payloads go through `adapters/qiskit_ibm/jsonable.py:to_jsonable`. It uses
  lossless tags for datetimes, complex numbers and non-finite floats, and it raises on unknown
  types.

## Troubleshooting

- **`ModuleNotFoundError: No module named 'qivot'` from `.venv/bin/qivot`.** Keep the checkout
  and its `.venv` outside iCloud-synced folders such as `~/Documents` and `~/Desktop`. In the
  former checkout under `~/Documents`, something set the `hidden` file flag on every entry of
  `.venv`'s `site-packages`; iCloud Drive is the suspected cause, not a confirmed one. Python
  3.12 and 3.13 skip hidden `.pth` files (`python -v -c pass 2>&1 | grep 'Skipping hidden'`
  shows it), so the editable install disappears. Tests are unaffected because pytest sets
  `pythonpath = ["src"]`. For the CLI, `PYTHONPATH=src .venv/bin/qivot ...` works.
  `chflags nohidden` on the `.pth` file is not a reliable fix: on 2026-12-24 the import still
  did not work afterwards, and the flag was set again when checked later. The checkout at
  `~/dev/qivot`, outside iCloud, showed no hidden flag in its new `.venv` (2026-12-24). A
  non-editable install (a built wheel or sdist, as users install) writes no `.pth` file and
  works with the flag set (ADR 0009, R1c findings).
