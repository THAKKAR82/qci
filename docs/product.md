# Product

## Vision

Qivot aims to become a vendor-neutral reliability and execution-intelligence layer for quantum
computing. The platform should eventually answer questions like these:

- Did this quantum workload actually improve?
- Did a regression come from the source code, from compilation, from statistical variation, or
  from hardware drift?
- Which available backend is most likely to run this specific workload successfully?
- Which execution strategy fits a given set of reliability, cost and latency requirements?
- Can an execution result be independently validated?
- How has this workload behaved historically across hardware and calibration states?

## Possible progression

This is a direction, not a commitment. Each step builds on data that the previous steps capture.

1. Quantum CI
2. Experiment system of record
3. Regression detection
4. Regression attribution
5. Quantum observability
6. Hardware and backend intelligence
7. Backend recommendation
8. Workload routing
9. Result validation
10. Vendor-neutral reliable quantum execution

## V1: Quantum CI

V1 is the instrumentation and regression foundation. The target workflow is:

```bash
qivot run examples/bell.py --backend fake_sherbrooke
qivot runs
qivot show RUN_ID
qivot compare RUN_A RUN_B
qivot test --baseline BASELINE
```

V1 is delivered in small slices, which `PLAN.md` tracks:

| Milestone | Delivers |
|---|---|
| M0 (done) | `run`, `runs` and `show`, with an immutable and inspectable run record |
| M1 (done) | `compare`, reporting what changed between two runs, with no judgments |
| M1.1 (done) | A sampling floor for TVD: how large TVD is expected to be from sampling alone |
| M1.2 (done) | Compare-time, workload-specific observables with uncertainty intervals |
| M1.3 (done) | Read-only live calibration snapshots, at zero QPU cost |
| M1.4 | Stale-noise check: a fake backend's frozen calibration against a live snapshot of the real device, for one run's footprint |
| M1.5 | Historical calibration backfill, once historical lookups are verified (D21) |
| M1.6 | Measurement ages for a footprint, then a pre-flight success estimate labeled as a model prediction |
| Deferred | M0.5 archival and richer measurement, `test --baseline` and regression detection |

## Who it is for, initially

Developers and researchers who write Qiskit workloads and want to know whether a change to
their code, the compiler settings or the target backend changed the outcome.

Local fake backends are Qivot's offline test harness, not its product environment. Their
calibration data is static, so they cannot exhibit drift. The first real-world evidence will
come from read-only live calibration snapshots in M1.3, which cost no QPU time. Paid hardware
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

Web UI, authentication, organizations, billing, machine learning models, automatic routing,
hosted or cloud infrastructure, and paid QPU access in tests.
