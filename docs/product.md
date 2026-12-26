# Product

## Vision

> Every quantum result should come with a record of how it was made, and the evidence to
> judge whether it can be trusted. Qivot is the reliability layer that provides it.

This is the direction, not a description of today. Today Qivot provides records and
comparisons: an immutable record of how each run was made, and a report of what differs
between two runs, or between two calibration snapshots. It does not prove that a result is
correct, and nothing it reports says that a result can be trusted.

Software teams know what their code does through three habits: version history, tests and
monitoring. Qivot aims to give quantum results the same three.

- **Version history.** Every run is recorded once and never changed: the source, the
  environment, the logical and compiled circuits, the calibration the device reported, and
  the counts. Two records can be compared section by section. (Built, M0 to M1.6.)
- **Tests.** A user states a condition once, for example how far an observable may move away
  from a group of earlier runs, and Qivot checks it each time, allowing for ordinary sampling
  variation. (M2, alerts; design in progress.)
- **Monitoring.** Stored calibration snapshots, and the ages of the values behind the qubits
  a workload uses, show what the device reported over time. (Snapshots and ages built; checks
  on them in M2.)

Every number says how it was obtained. Nothing Qivot reports says why a result changed, or
that it is good.

Qivot does not choose devices: it neither recommends a backend nor routes workloads.

## How it could grow

This is a direction, not a commitment. Each stage builds on records the previous one keeps.

1. **A tool.** One developer records runs, compares them and reads calibration ages on their
   own machine. This is Qivot today.
2. **A team habit.** A team keeps its baseline runs and its checks in version control, and
   runs the checks in CI and on a schedule, so that a change in a result is noticed when it
   happens, with the record of how each result was made. M2 is the first step.
3. **A shared standard.** A result handed to someone else, or published, comes with its
   record and the checks it was held to, in a provider-neutral form that others can read and
   reproduce. Not designed; it needs, among other things, the answers to D29 and a record
   format that others can read.

## V1: Quantum CI

V1 is the instrumentation foundation: record runs, compare them, and read the calibration
behind them. The workflow today:

```bash
qivot run examples/bell.py --backend fake_fez --seed 7
qivot runs
qivot show latest
qivot compare 'latest~1' latest
qivot snapshot capture --backend ibm_fez
qivot snapshot ages ibm_fez:latest --footprint-run latest
```

M2 adds a command for checks the user writes; its name and shape are decided in its ADR.

V1 is delivered in small slices, which `PLAN.md` tracks:

| Milestone | Delivers |
|---|---|
| M0 (done) | `run`, `runs` and `show`, with an immutable and inspectable run record |
| M1 (done) | `compare`, reporting what changed between two runs, with no judgments |
| M1.1 (done) | A sampling floor for TVD, its validation experiment, and the shared-seed guard |
| M1.2 (done) | Compare-time, workload-specific observables with uncertainty intervals |
| M1.3 (done) | Read-only live calibration snapshots, at zero QPU cost |
| M1.4 (done) | `snapshot compare-run`: a fake backend's frozen calibration against a live snapshot of the real device, for one run's footprint |
| M1.5 (done) | `snapshot backfill`: historical calibration documents, for personal, local research use only (D29) |
| R1 (0.1.0 and 0.2.0 on TestPyPI) | Packaging, the per-user store, `where`, `doctor`, selectors and summary-first output. The PyPI release waits on D29(a) |
| PR #10 (done) | The interactive terminal hub (`qivot`, `qivot browse`) |
| M1.6 (done) | `snapshot ages`: measurement ages for a footprint, stored re-measurement intervals, and pre-flight for a workload file. The modeled no-error probability is designed (ADR 0012) and deferred |
| M2 (design in progress) | Alerts: checks the user writes, evaluated against stored records |
| After M2 | A CUDA-Q adapter as the second provider |
| Deferred | M0.5 archival and richer measurement; the modeled no-error probability |

## Who it is for, initially

Developers and researchers who write Qiskit workloads and want to know whether a change to
their code, the compiler settings or the target backend changed the outcome.

Local fake backends are Qivot's offline test harness, not its product environment. Their
calibration data is static, so they cannot exhibit drift. The first real-world evidence comes
from read-only live calibration snapshots (M1.3), which cost no QPU time. Paid hardware
execution comes later.

The initial customer is an open product decision, tracked as D17 in `PLAN.md`. The candidates
are HPC centers operating QPUs and teams running error-mitigated experiments.

## Product principles

- **Vendor-neutral internally.** IBM is the first adapter, not the architecture.
- **Raw data is an asset.** The historical dataset may become the most valuable thing Qivot owns,
  so nothing is discarded merely because Qivot does not use it yet.
- **No fabricated certainty.** Every number says how it was obtained. Attribution is a research
  problem and is never presented as proven when it is a heuristic.
- **Reliability product, reliable code.** Tests are part of the product.

## Explicitly out of scope for V1

Web UI, authentication, organizations, billing, machine learning models, backend
recommendation, automatic routing, hosted or cloud infrastructure, and paid QPU access in
tests.
