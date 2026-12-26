# ADR 0012: Modeled no-error probability (pre-run estimate)

- **Status:** Accepted (2026-12-26, with the user's answers and amendments a to f; see
  "Decisions of 2026-12-26" at the end). Design only; no code. The implementation sub-steps
  are in the deferred backlog, unscheduled, until a user asks for a pre-run estimate. No
  hardware use is approved.
- **Date:** 2026-12-26 (proposed and accepted)
- **Milestone:** M1.6e (`PLAN.md`). Branch `docs/m1.6e-estimate-design`. ADR 0011 section 10
  set the boundary this ADR works within: a named model over the same footprint and snapshot,
  labeled `EvidenceKind.MODEL_PREDICTION`, kept apart from the ages report, with paid hardware
  validation approved separately.

## Context

Before running a circuit, a user may want one number that summarizes the calibration of the
resources the circuit will use. The usual number is the product, over the circuit's
operations, of one minus each operation's reported error, often called the "estimated
success probability" (ESP). Qivot already has what it needs to compute one: a footprint with
the count of every operation on its exact physical qubits (`PhysicalOperation.count`, ADR
0004), the stored snapshot's values, and an offline compilation for circuits not yet run (ADR
0011 section 7).

The question is not whether the product can be computed. It is what the number means, whether
it tells a user more than counting two-qubit gates does, and whether Qivot should show it at
all, given that Qivot reports differences and ages without judging them (CLAUDE.md rule 8).

### What published evaluations found

Read on 2026-12-26. Each item says what was read: a full text, a summary, or an abstract only.

1. **Saad, "Calibration-Based Noisy Simulators versus Real Quantum Hardware Across
   Sessions"**, preprint, arXiv:2612.15947 (December 2026), full text read
   (<https://arxiv.org/abs/2612.15947>). Twelve circuits (GHZ, Bernstein–Vazirani, Grover,
   QFT round trip) on `ibm_marrakesh`, `ibm_kingston` and IQM Garnet, seven sessions over five
   weeks, 252 runs, with the calibration captured at submission. ESP is the product of
   (1 − gate error) over non-virtual gates and (1 − readout error) over measured qubits. The
   reported figures: Spearman ρ with observed Hellinger fidelity 0.88 for ESP, 0.91 for an Aer
   simulator built from the same calibration, −0.83 for the two-qubit gate count. With a linear
   fit held out one session at a time, mean absolute error (MAE) 0.085 for ESP, 0.079 for the
   simulator, 0.143 for the two-qubit count. The simulator over-predicted hardware fidelity on
   all three devices by 0.085 to 0.114 on average, and by up to 0.30 on QFT circuits. The gap
   grew with two-qubit count. On the IBM devices the reported two-qubit error had to be
   multiplied by 3 to 4 to match. The author also drops IBM Heron's `measure` gate error,
   which equals the readout error, "so readout error is applied once".
2. **Appel, "Transpilation-Aware Multi-Vendor QPU Scheduling with Predicted Post-Transpilation
   Fidelity"**, preprint, arXiv:2611.27927 (November 2026), full text searched and the hardware
   sections read (<https://arxiv.org/abs/2611.27927>). On 102 mirror circuits on three IBM
   Heron devices (306 executions, 2000 shots each), ESP from the transpiled circuit ranked the
   measured success probability with ρ = 0.95 and MAE 0.10. A noisy simulation reached ρ = 0.97
   but over-estimated success by about 0.17, which the author attributes to noise the model
   omits (crosstalk, drift). Between two near-identical devices, ESP from device-mean error
   rates chose the device with the higher measured success for 48% of circuits. A per-qubit,
   per-coupler ESP on the transpiled circuit chose it for 77%. The paper uses mirror circuits
   since "Raw Hellinger fidelity of the plain circuits is unusable as a label" for outputs
   that are close to uniform. The 306 executions took 177 s of QPU time.
3. **Escofet et al., "An Accurate and Efficient Analytic Model of Fidelity Under Depolarizing
   Noise Oriented to Large Scale Quantum System Design"**, arXiv:2503.06693v2 (2025), full text
   searched and the relevant sections read (<https://arxiv.org/abs/2503.06693>). On IBM Eagle
   hardware, ESP over-estimated the measured success rate: MAE 0.229, R² 0.341. Adding a
   per-layer T1/T2 factor applied to every qubit, idle or not, gave MAE 0.080, R² 0.891. The
   authors say ESP "does not account for how errors propagate through the system", so it
   depends only on gate counts and their error values, not on the circuit's structure. Their
   T1/T2 factor is a worst-case bound that also runs during gates, so it overlaps with what the
   gate errors already contain.
4. **Nishio et al., "Extracting Success from IBM's 20-Qubit Machines Using Error-Aware
   Compilation"**, arXiv:1903.10963 (ACM JETC 2020), full text searched
   (<https://arxiv.org/abs/1903.10963>). This paper defines ESP = ∏(1 − εᵢ). ESP chose the
   higher-fidelity of two routes in 62.5% to 70% of cases, and the best of seven circuits in
   25% (chance: 1/7). The authors list three reasons for the misses: the error value mixes
   bit-flip and phase-flip errors, crosstalk, and drift faster than calibration. In their words
   a single-number gate metric is "a useful but imperfect guide".
5. **McKay et al., "Benchmarking Quantum Processor Performance at Scale"**, arXiv:2311.05933,
   read through alphaXiv's generated summary, not the full text
   (<https://arxiv.org/abs/2311.05933>). Gate errors measured while neighboring gates run
   (layer fidelity) were higher than isolated randomized-benchmarking errors on a
   fixed-coupling Eagle device, much less so on a tunable-coupler Heron device. Isolated
   randomized benchmarking does not see always-on ZZ crosstalk.
6. **"Benchmarking Fidelity Metrics of Quantum Computers"**, IEEE QCE 2025
   (DOI 10.1109/QCE65121.2025.00045), abstract page only
   (<https://rqs.umd.edu/publications/benchmarking-fidelity-metrics-quantum-computers>).
   In simulation with IBM-derived noise models on SupermarQ circuits, ESP had a Spearman
   correlation of 0.88 with density-matrix fidelity. No hardware correlation is given in the
   abstract.

Two of these are single-author preprints from November and December 2026, and one was read as
a summary and one as an abstract only. Their figures are evidence, not settled values. Read
together: the product orders circuits well when they differ in size, it is optimistic in
absolute terms, the optimism grows with two-qubit count, and most of the reported rank
correlation is shared with the two-qubit count itself. Item 2's device-choice result and item
4's route-choice result are the only ones read that compare circuits of similar size. There
the product picked the higher-success option 62% to 77% of the time, against 50% for a coin
flip between two options.

### Facts from the code and the committed fixture

Checked on 2026-12-26 on this branch (from `main` at `be4e458`) with the installed `qiskit`
2.6.3, `qiskit-aer` 0.18.4 and `qiskit-ibm-runtime` 0.50.1, and the committed fixture
`tests/fixtures/snapshots/ibm_fez.json`. No store was opened and no network call was made.

- The footprint counts every operation on its ordered physical qubits
  (`PhysicalOperation(name, qubits, count)`). The ages report lists each resource once; an
  estimate must use the count.
- The footprint has no timing. `compare/footprint.py` rejects statements with durations and
  skips barriers. An idle term needs a schedule, which needs per-operation durations and the
  barriers.
- In the fixture, `gate_error` is exactly 1.0 on 8 of 352 `cz` entries and on every
  single-qubit gate (`id`, `rx`, `sx`, `x`, `xslow`) of one qubit. `T2` is missing on 1 of 156
  qubits. `init_error` is present on 116 of 156. `reset` has a `gate_length` and no
  `gate_error`. `rz` has `gate_error` 0 and `gate_length` 0 (D24). The `measure` gate's
  `gate_error` equals the qubit's `readout_error` on all 156 qubits. No qubit has
  `T2 > 2·T1`.
- `gate_length`, `readout_length` and `measure` `gate_length` are configured durations, not
  measurements (D24, ADR 0011 section 4).
- IBM's `gate_error` comes from randomized benchmarking. Aer reads it as an average gate
  infidelity. In `qiskit_aer/noise/device/models.py`, `_device_depolarizing_error` composes a
  thermal-relaxation channel for the gate's duration with a depolarizing channel whose
  strength is reduced so that the composition's average gate infidelity equals the reported
  `gate_error`. Decoherence during a gate is therefore inside the reported gate error, and Aer
  does not count it twice. Aer also clamps out-of-range values without saying so: a
  `gate_error` above its physical maximum is cut to that maximum.

## Decision

### 1. The quantity and its name

**Decision.** The quantity is the **modeled no-error probability**: the probability that no
error occurs in a stated stochastic error model built from one snapshot's values for one
footprint. Every modeled error is an independent random event: a Pauli fault after a gate, a
bit flip at a measurement, a Pauli fault during an idle period. The number is that model's
probability that none of these events happens in one shot.

It is not:

- the probability of a correct answer. In the model itself some faults leave the output
  unchanged, so the model's probability of the ideal output is at least this number, not equal
  to it. On hardware, unmodeled errors push the other way.
- a fidelity, a Hellinger fidelity or a predicted total variation distance. It says nothing
  about how far an observed distribution will be from the ideal one.
- a statement about the hardware's real error process. It is a function of the snapshot's
  numbers and of the assumptions in section 2.

The text output names it "modeled no-error probability". JSON uses
`modeled_no_error_probability`. The method identifier is `qivot.no_error_model.1`. Every
output says in one line what it is not (section 5).

**Alternatives.**

- *"Estimated success probability" (ESP).* It is the literature's name, and it would make
  Qivot's figure easy to find. Rejected for the label: "success" invites reading it as the
  chance of a correct answer, which section 1 rules out. The documentation says that the
  quantity is in the ESP family and how it differs (section 2).
- *"Predicted fidelity".* Rejected: fidelity is a different quantity, and a prediction of it
  would need a model of how errors propagate.
- *"Calibration product" or "error budget".* They are accurate but say nothing about what the
  number is a probability of. Rejected for the primary label; "product" can appear in the
  method description.

### 2. The model

**Decision.** Three factors, multiplied, each over the footprint's operations as compiled.

1. **Gates.** For each non-virtual gate occurrence, the factor is 1 − pₑ. Here
   pₑ = r·(d + 1)/d, r is the snapshot's `gate_error` for that gate on those ordered qubits,
   and d = 2ⁿ for an n-qubit gate. This reads r as the average gate infidelity of a
   depolarizing channel and pₑ as that channel's probability of a non-identity Pauli fault:
   1.5·r for one-qubit gates and 1.25·r for two-qubit gates. Repeated gates count every time:
   a gate applied k times on the same qubits contributes (1 − pₑ)ᵏ.
2. **Readout.** For each measurement occurrence, the factor is 1 − `readout_error` of the
   measured qubit. The `measure` gate's `gate_error` is not used, since it repeats the readout
   error (fixture fact above).
3. **Idle.** For each footprint qubit, each idle period of length t contributes
   (1 + e^(−t/T1) + 2·e^(−t/T2)) / 4. This is the probability of no Pauli fault in the Pauli
   approximation of amplitude and phase damping: pₓ = p_y = (1 − e^(−t/T1))/4 and
   p_z = (1 − e^(−t/T2))/2 − (1 − e^(−t/T1))/4. A period is a stretch of time in which the
   qubit is between its first and its last non-virtual operation and is not under any gate,
   measurement or reset. Explicit `delay` operations are idle time.

The schedule is computed by Qivot from the transpiled OpenQASM 3 and the snapshot's
configured durations, as late as possible, with barriers as synchronization points. Virtual
`rz` takes no time. Qivot does not know the schedule the provider will use, and this is
stated in the assumptions.

**Not counting decoherence twice.** Decoherence during a gate is part of that gate's measured
error (fact above), and decay during readout is part of `readout_error`. The idle term
therefore covers only time in which a qubit is under no operation. In particular, it never
runs during the qubit's own gates (Escofet et al.'s factor does, by design, as a worst-case
bound). Qubits that wait while other qubits are being measured or gated are idle, and that
time is counted. Time before a qubit's first operation is not counted: the qubit is still in
its initial state, which T1 and T2 do not change.

**Left out, and said so in every output.** Crosstalk and errors that appear only when gates
run at the same time (McKay et al.). Leakage out of the qubit subspace. Coherent errors,
which can add up faster than independent faults. Correlated errors. Drift between the
snapshot and the execution. State-preparation error: `init_error` is reported only for some
qubits, and IBM's `readout_error` comes from prepare-and-measure experiments, so adding it
could count preparation twice. Measurement-induced effects on neighbors. Dynamical decoupling
or other provider scheduling, which changes idle error. Asymmetric readout
(`prob_meas0_prep1` and `prob_meas1_prep0`): the average is used. Error mitigation of any
kind.

**Alternatives.**

- *The literature convention, 1 − r per gate.* This is ESP as published (items 1 to 4), so
  figures could be compared directly. Rejected as the definition: it mixes an average
  infidelity with a probability, so the product is not the no-error probability of any one
  stated model. The difference is small per gate but grows with depth. The JSON also gives the
  literature-convention product without the idle term (`esp_convention_product`), labeled as
  such, so a user can compare with published figures. This is an open question (Q2).
- *Gates and readout only, no idle term.* Simpler, and it needs no schedule. Rejected: Escofet
  et al. report that coherence terms account for most of the gap between ESP and hardware on
  IBM Eagle (MAE 0.229 to 0.080). The idle term is also the only part that depends on circuit
  structure beyond counts. It stays a candidate to remove if validation shows it adds nothing
  (section 6).
- *Escofet et al.'s per-layer T1/T2 factor on every qubit.* Rejected: it applies decay during
  gates as well, which counts decoherence a second time by design.
- *A full noisy simulation (Aer).* It ranks slightly higher in items 1 and 2. Rejected as the
  estimate: its cost grows exponentially with width, it is optimistic by similar amounts, and
  it would make Qivot construct noise models in the product. It is used only in offline
  validation (section 6).
- *A learned model.* Rejected: Qivot has no training data, and CLAUDE.md rule 7 excludes ML.

### 3. Inputs and gaps

**Decision.** Inputs come only from the chosen snapshot and the footprint (a stored run or one
offline compilation, as in ADR 0011 sections 6 and 7). A gap is never filled with a default
and never dropped. When any required input is unusable, the report has no number: its status
says why, and every affected resource is named.

| Case | Behavior |
|---|---|
| Repeated gates | Each occurrence counts (`PhysicalOperation.count`), unlike the ages report, which lists each resource once. |
| `rz` (virtual) | Factor 1 by assumption; listed with its count under "treated as error-free (virtual)". Its 0 is a configured value, not a measurement (D24). |
| `reset` | No provider error value exists. Listed with its count under "not modeled"; its duration is not idle time. The number is shown, and the label says it excludes those operations. |
| `gate_error`, `readout_error`, `T1` or `T2` missing for a footprint resource | No number. Status `missing_input`, naming each resource and parameter. Never zero, never a device average. |
| `gate_error` ≥ d/(d + 1) (2/3 for one qubit, 4/5 for two; includes the 1.0 in the fixture) | No number. Status `out_of_range`, naming each. pₑ would be at least 1, and a provider value of 1.0 marks a resource whose error was not measured as a usable rate. Aer clamps such values without saying so; Qivot does not. |
| `readout_error` ≥ 0.5, `T2 > 2·T1` | `readout_error` ≥ 0.5 is computed and listed under "noted values". `T2 > 2·T1` makes p_z negative, so the Pauli approximation does not hold: no number, status `out_of_range`. |
| Configured durations | Used only for the schedule; listed under assumptions as configured values, never as measurements. A missing duration for a scheduled operation means no number (`missing_input`). |
| Dynamic circuits (control flow) | No number. Status `unsupported_dynamic`, as in the footprint: branch counts and timing are unknown before execution. |
| Footprint `unavailable` | No number, the footprint's reason shown. |
| Dates that look old | The estimate never reads `measured_at` and never adjusts a value for age. The report shows the snapshot's `calibrated_at` and the oldest and newest `measured_at` among the inputs it used, without comment, and points to `qivot snapshot ages`. |
| Fake backend run | As in ADR 0011 amendment b: a fake run's footprint is accepted only against its mapped device, with the presence check. |

**Alternatives.** A partial product over the terms that are available, labeled "partial".
Rejected for version 1: a partial product is larger than the full one would be, so it reads as
a larger probability exactly when data is missing. An option to compute it anyway is an open
question (Q4).

### 4. Uncertainty

**Decision.** The provider publishes no error bars for these values, and Qivot invents none:
no confidence interval, no ± and no error propagation from assumed spreads. The report shows
what can be stated honestly:

1. **The three factors and the product**, so a user sees which part dominates. With
   `--verbose`, every resource's factor and count.
2. **The inputs' dates** (section 3) and the snapshot ID.
3. **The validation status of the method version**: "offline arithmetic check only; not
   validated on hardware", until stage 2 of section 6 is done and accepted. After that, a
   one-line pointer to the recorded results.
4. **A limitation line** from the published evidence: in the studies read, products of this
   kind were higher than observed hardware results, by more for circuits with more two-qubit
   gates.

Precision: the text rounds to two digits of precision (0.92, 0.0031); JSON gives the full value.
Two digits do not claim an uncertainty; they avoid showing digits that the inputs do not
support.

**Alternatives.**

- *Bootstrap or propagate an assumed spread* (for example, a relative error on each value).
  Rejected: the spread would be invented, and an interval would look measured.
- *The spread over the user's stored snapshots:* recompute with the same footprint against
  every stored snapshot of the device in a window, and show the minimum, median and maximum.
  This uses real stored values (M1.6c history) and shows how much the provider's numbers
  moved, but it is not an uncertainty of this estimate, and it would add the history machinery
  to the first version. Proposed for a later version, labeled "variation of the provider's
  values over stored snapshots, not an uncertainty interval" (Q5).

### 5. Output

**Decision.** A separate command and report, `qivot snapshot no-error <SNAPSHOT>
(--footprint-run RUN | --workload PATH [compile options]) [--json] [--verbose]`. It is read-only
and offline, never stored, and uses the selectors, footprint sources, fake-to-device mapping
and compile options of `qivot snapshot ages`. It is not part of the ages report, and the ages
report never shows it. New report model `NoErrorEstimateReport` (schema version 1), with
`estimate_report_id` hashing the method version, the snapshot ID and the footprint source. Its
metric carries `EvidenceKind.MODEL_PREDICTION`, `method` `qivot.no_error_model` and
`method_version` `1`. Exit codes are as for `snapshot ages`: 0 for every report, including
reports without a number; 1 for selectors that match nothing; 2 for usage errors.

Example (made-up IDs and numbers, the worked example below):

```text
Modeled no-error probability (MODEL_PREDICTION, qivot.no_error_model.1)
Snapshot 01JEXAMPLE0000000000000000  ibm_example  calibrated 2027-01-10T06:30:00Z (live capture)
Footprint: stored run 01JEXAMPLERUN0000000000000 (fake_example, mapped to ibm_example)

Modeled no-error probability: 0.92
  gates    0.98   10 gate operations (4 two-qubit), 0 rz treated as error-free (virtual)
  readout  0.96   3 measurements
  idle     0.99   1.6 µs idle over 3 qubits, as-late-as-possible schedule
Two-qubit gate operations in the footprint: 4
Inputs dated 2027-01-08T06:30:00Z to 2027-01-10T05:30:00Z (see qivot snapshot ages)

This is the probability that none of the modeled errors occurs. It is not the probability
of a correct result, not a fidelity and not a predicted distance between distributions.
Validation: offline arithmetic check only; not validated on hardware.
Assumptions:
  1. Every modeled error is independent; gate errors are read as depolarizing infidelities.
  2. Idle time comes from Qivot's own schedule and the snapshot's configured durations;
     the provider's schedule is not known.
  3. Not modeled: crosstalk, leakage, coherent and correlated errors, drift after the
     snapshot, state preparation, dynamical decoupling, error mitigation.
  4. In published comparisons, products of this kind were higher than hardware results,
     more so with more two-qubit gates.
This report is never stored.
```

The assumptions are printed in the summary as well as with `--verbose`, and JSON carries them
as a list. The two-qubit gate count is always printed next to the number (section 7).

**What the output never does.** No label such as good, poor, risky or acceptable. No threshold
and no color by value. No comparison of two estimates, and no suggestion to change a seed, a
layout, a device or an optimization level. Qivot does not search over compilations for a
higher estimate. A user who runs the command twice with different seeds sees two reports and
draws their own conclusions. No hub entry in the first version.

**Alternatives.**

- *Add the number to the ages report.* Rejected: ADR 0011 keeps ages free of predictions, and
  a reader would take the age and the estimate as one judgment.
- *A `--best-seed` or layout search.* Rejected: it is advice, and section 6 has not shown that
  the estimate ranks compilations of the same circuit.
- *Show the number only with `--verbose`.* Rejected: assumptions that are not always visible
  would be skipped.

### 6. Validation

Validation has two stages. Its circuits, measures and keep/drop rule are fixed here, before
any data exists. Each stage's script is committed before it generates data (CLAUDE.md step
workflow, item 6). A change to the model after data is seen is a new method version with a
new validation, never a re-analysis of the same data.

**Stage 1: offline, no network (part of the first implementation step).** This stage checks
the arithmetic and the implementation against the model's own definition. It says nothing
about real hardware.

- **Inputs.** The committed `ibm_fez` fixture; a target built from it as in ADR 0011 section 7;
  the stage 2 circuit set (below), compiled with fixed seeds and fixed layouts that avoid every
  resource with a `gate_error` out of range.
- **Check A, independent recomputation.** A second implementation in the experiment script,
  written from section 2 alone, recomputes each estimate. Agreement to a relative 1e-12 is
  required for every circuit.
- **Check B, simulation of the model itself.** An Aer noise model built in the experiment script
  from the same snapshot values: a Pauli channel after each gate with the section 2 fault
  probability, a Pauli idle channel on each scheduled idle period inserted as explicit delays,
  and a symmetric bit flip with `readout_error` at each measurement. For each mirror circuit,
  with its random Pauli layer (amendment b), 20,000 seeded shots give the return probability R̂
  (the fraction of shots equal to that circuit's computed ideal bitstring). In this model a
  shot with no fault always returns the ideal bitstring, so the model's return probability is
  at least the estimate. Required: for every circuit, the estimate is at most the one-sided
  99.9% Clopper–Pearson upper bound of R̂. A violation means a defect in the code or the
  schedule, to be found and fixed before stage 2. It is not a model result. This check is
  one-sided: an estimate far too low would still satisfy it. Check D closes that side.
- **Check D, direct Monte Carlo of the modeled fault events (amendment e).** Independently of
  Aer and of the estimate's code, the script lists every modeled fault event of the circuit
  (one per gate occurrence, one per measurement, one per scheduled idle period, each with its
  section 2 probability), draws each event independently in 10⁶ seeded trials, and counts the
  trials with no event. Required: for every circuit, the estimate lies inside the two-sided
  99.9% Clopper–Pearson interval of that fraction. An estimate too high or too low is caught.
- **Check C, descriptive.** The same circuits under Aer's `NoiseModel.from_backend` built from
  the same snapshot (depolarizing plus thermal relaxation, asymmetric readout). Report R̂, the
  estimate and their difference per circuit, and the within-group Spearman ρ (measure M1
  below). No rule applies: this model is not the estimate's model, and agreement with it says
  nothing about hardware.
- Building noise models in an experiment script is new for this project (the product never
  builds one, `docs/architecture.md`). It is confined to `experiments/`, as approved with this
  ADR (Q7, 2026-12-26).

**Stage 2: real hardware (needs the user's separate approval before any job is submitted).**

- **Device and sessions (Q9: a proposal only; no hardware use is approved).** One device,
  `ibm_fez` (the device with the most stored history), three sessions on three different days
  within 14 days. In each session: `qivot snapshot
  capture` immediately before submission and immediately after the last job ends, one job
  containing every circuit in a random order drawn from a logged seed, and the job ID, queue
  time and both snapshot IDs recorded. The estimate uses the snapshot captured before
  submission.
- **Circuits (fixed now; amendments a and b).** Mirror circuits: a seeded random X layer, the
  forward circuit C, a barrier, a seeded random Pauli layer P (one of I, X, Y, Z on each
  qubit), a barrier, C†, and measurement of every qubit. The Pauli layer keeps coherent errors
  in C and C† from simply cancelling each other. For a Clifford circuit C, C†·P·C is a Pauli
  operator up to a phase, so the ideal output is still one known bitstring. The script
  computes it for each circuit with a stabilizer simulation and records it before any data.
  Three families, three widths each (4, 6 and 8 qubits): a GHZ ladder, a layered random
  Clifford circuit with 4 layers, and a layered random Clifford circuit with 8 layers. Each
  layer has seeded random single-qubit Cliffords and nearest-neighbor `cz` on the chain. That
  makes 9 logical circuits. **Only Clifford circuits are tested**, and the results say nothing
  about non-Clifford circuits. The QFT, in the proposal, was replaced (amendment a): on a
  linear chain it needs routing, which the layout rule below excludes. For 8 qubits with
  `qiskit` 2.6.3, the user found 68 `cz` all-to-all and 179 on a line. A recheck on this
  branch found 68 and 173 (optimization level 1, seed 7, basis `cz`, `sx`, `rz`, `x`). Either
  way routing adds more than 100 `cz`.
- **Layouts (fixed now).** Each logical circuit is placed on 4 distinct linear chains of the
  device, given as the initial layout, so that no routing is needed and the two-qubit count is
  the same on every chain. The chains are drawn once, with a recorded seed, from chains whose
  resources all have usable values in the latest stored `ibm_fez` snapshot at the time the
  script is committed, and they are then fixed for all sessions. If a chain has an
  out-of-range or missing value in a session's snapshot, that execution still runs and is
  excluded from analysis, with the reason recorded. Transpilation: optimization level 1, a
  fixed seed, no further layout or routing.
- **Size.** 9 circuits × 4 chains × 3 sessions = 108 executions of 2,000 shots each. Item 2
  reports 177 s of QPU time for 306 executions of 2,000 shots on the same device family; at
  that rate this is about 60 s, an estimate, not a quote. The approval request will state a
  cap (proposed: 180 s in total).
- **Measures (fixed now).**
  - R̂: the return probability per execution.
  - E: the modeled no-error probability. C: the two-qubit gate count. E₀: the literature
    convention product, descriptive only.
  - **M1 (primary, within group).** A group is one logical circuit in one session: 4 chains
    with the same two-qubit count. M1 is the mean over the 27 groups of Spearman ρ(E, R̂). Its
    95% percentile interval comes from a bootstrap over the 9 logical circuits as clusters,
    each drawn with its 3 session groups (10,000 resamples, fixed seed; amendment c). The same
    circuits and chains repeat across sessions, so the 27 groups are not independent. C is
    constant within a group and carries no information there. M1 asks whether E carries any
    information that the count does not.
  - **M2 (secondary, across all executions).** Held-out MAE of two fits, leaving one session
    out at a time: R̂ = a + b·E for the estimate, and R̂ = A·exp(−b·C) for the two-qubit count
    (amendment d). Each fit has two parameters, and the exponential form gives the count the
    decay shape that a straight line would deny it. The difference MAE(C) − MAE(E) gets a 95%
    bootstrap interval, resampling logical circuits as clusters.
  - **Descriptive, no rule (amendment d).** M1 computed the same way for two simpler products:
    readout alone (the product of 1 − `readout_error` over the measured qubits) and the
    published product E₀. Findings states whether either does as well as the full model,
    meaning its M1 point value is at or above the lower end of the full model's M1 interval.
    M1 is also reported for E without its idle term (Q3), so the idle term's effect is
    visible.
- **Keep/drop rule (fixed now).** Keep the method only if all three hold: the lower end of M1's
  interval is above 0, M1's point value is at least 0.4, and M2's interval lies entirely above
  0 (E's held-out error lower than C's). Otherwise the recommendation is to drop the estimate:
  no command is released, the stage 1 code stays in `experiments/` only, and the result is
  recorded in this ADR's Findings. The rule is not tuned after the data is seen.
- **Plausibility of the rule (amendment f).** An outside simulation of this plan, run outside
  this repository on the `ibm_fez` fixture with assumed noise levels, was reported with the
  acceptance. In it, the rule kept an estimate that carried no within-group information about
  1% of the time and kept a useful one about 98% of the time. The noise levels were assumed, not measured, so this is a
  plausibility check of the rule, not a guarantee of how it behaves on hardware. That
  simulation is not part of this repository and was not rerun here.
- **What stage 2 does not show.** Results on one device family, three sessions and mirror
  circuits do not carry over to other devices, to circuits whose ideal output is a
  distribution, or to future calibration procedures. A kept method is reported as "ranked
  return probability on N groups of mirror circuits on `ibm_fez` in sessions of DATES".
- **Data.** Raw counts, job IDs and the snapshots stay in the user's local store and local
  files, as D29 requires for provider data. Only aggregate figures go into Findings.
- **Execution path.** Qivot cannot submit to real hardware: execution uses fake backends only,
  and live hardware execution is in the deferred backlog. Stage 2 therefore needs either an
  experiment script that submits with `qiskit-ibm-runtime` directly, or the product feature.
  Decided (Q8): the experiment script; live hardware execution in the product stays in the
  backlog.

**Alternatives.** *Hellinger fidelity or TVD against an ideal distribution as the measure.*
Rejected: for outputs close to uniform these measures barely move under noise (item 2), and
the estimate does not predict them anyway. *Pooled correlation across circuits of different
sizes as the primary measure.* Rejected: it mostly measures circuit size, which the two-qubit
count already captures (item 1: ρ 0.88 against −0.83). *Hardware first.* Rejected: a defect
found offline costs nothing to fix.

### 7. The baseline: counting two-qubit gates

**Decision.** The two-qubit gate count of the same footprint is printed beside every estimate,
and stage 2 compares the two directly (M1 and M2). If stage 2's rule does not keep the
estimate, the recommendation is to drop the estimate, not to qualify it. The count stays
available on its own: it is a calculated value already derivable from the footprint, needs no
model, and makes no prediction.

**Why the count is the right baseline.** In item 1 the count alone reached a rank correlation
of −0.83 against 0.88 for the product, and on deep circuits the product's absolute error grew
with the count. The estimate is worth its assumptions only if it adds information that the
count does not have, that is, if it ranks placements and circuits whose counts are equal.

**Alternatives.** *Depth, or depth × two-qubit count.* It was weaker than the count in item 1
(MAE 0.196) and is not used as the baseline. *Mean two-qubit error of the footprint's pairs.*
A useful diagnostic, but it is itself a calibration summary, and the question here is what a
model adds over no model.

### 8. Is this worth building?

**For building it.**

- It is cheap: the inputs are already stored, and the computation is a product over the
  footprint plus a schedule.
- The evidence read says it orders circuits about as well as a full noisy simulation (items 1
  to 3) and, in the two same-size comparisons read, picks the higher-success option more often
  than chance (items 2 and 4).
- Users compute it anyway, often without stating assumptions or counting repeats. A version
  that names its model, shows its gaps and refuses out-of-range inputs is more honest than an
  ad hoc one.
- Qivot already has the hard parts: exact footprints, stored snapshots, offline compilation
  and no-network tests.

**Against building it.**

- It is the first predictive output in a product whose rule is to report differences and
  never judge them. Whatever the label, a number between 0 and 1 will be read as "chance it
  works".
- Its absolute values are optimistic, by up to 0.30 on deep circuits in item 1, and the
  missing error sources (crosstalk, drift) are the ones users most need to know about.
- Most of its published rank correlation is shared with the two-qubit count, which needs no
  model. The same-size evidence is thin: one paper from 2019 on 20-qubit devices and one
  2026 preprint.
- It invites seed and layout shopping, which Qivot will not offer but cannot prevent, and
  which stage 2 has not shown to work.
- It adds a schedule, a model, a validation study and paid hardware time, plus a method to
  maintain as providers change their calibration procedures.

**Recommendation.** Build it only behind the validation gate, in this order: stage 1 with the
core computation (no user-facing command), then stage 2 with the user's approval, then the
command only if the keep/drop rule keeps it. If stage 2 is not approved, stop after stage 1
and leave the estimate unreleased. The design is cheap to carry to that point, and the
evidence does not justify releasing it without Qivot's own within-group test. The two-qubit
count is worth showing whatever happens.

**Decision of 2026-12-26 (Q10).** The design is accepted. The implementation sub-steps M1.6f,
M1.6g and M1.6h are moved to the deferred backlog, unscheduled, until a user asks for a pre-run
estimate. Nothing in this ADR is built until then, and the order above applies when it is.

### 9. Versioning and what does not change

New identifiers: `qivot.no_error_model.1` (method) and `NoErrorEstimateReport` schema version
1. Unchanged: `ComparisonPolicy.version` (`qci.compare.v3`), `ENGINE_VERSION`, every existing
method identifier, both store schemas, the ages report and its IDs, and every existing
command's output. A change to the model, the schedule rule, the conversion or the gap rules is
a new method version.

## Plain-English summary

Every gate, measurement and waiting period in a circuit has some chance of going wrong. IBM
publishes a number for each gate and each measurement, and the qubit lifetimes T1 and T2.
This feature multiplies the chances that each step goes right, using the numbers from one
stored calibration snapshot for exactly the qubits and connections your circuit uses, and
counting a gate as often as it appears. The result is the chance that none of those modeled
things go wrong. It is a statement about a simple model, not a forecast of your results.

**Worked example (all numbers made up).** A three-qubit circuit on the made-up device
`ibm_example` is run forward and then backward (a mirror circuit), so each gate appears
twice.

- Six `sx` gates, two on each qubit, each with `gate_error` 0.0003. Read as a depolarizing
  infidelity, the chance of a fault is 1.5 × 0.0003 = 0.00045 per gate, so these six give
  (1 − 0.00045)⁶ ≈ 0.9973.
- Two `cz(0,1)` with `gate_error` 0.003: fault chance 1.25 × 0.003 = 0.00375 each, so
  0.99625² ≈ 0.9925. Two `cz(1,2)` with 0.006: 0.0075 each, so 0.9925² ≈ 0.9851. Gate
  factor: 0.9973 × 0.9925 × 0.9851 ≈ 0.975.
- Readout errors 0.010, 0.015 and 0.020: 0.990 × 0.985 × 0.980 ≈ 0.956.
- Idle: qubit 0 waits 0.6 µs in total (T1 150 µs, T2 100 µs), qubit 1 0.2 µs (T1 120, T2 90),
  qubit 2 0.8 µs (T1 80, T2 60). The idle formula gives 0.9960, 0.9985 and 0.9909, so the
  idle factor is ≈ 0.985.
- Modeled no-error probability: 0.975 × 0.956 × 0.985 ≈ 0.92. Two-qubit gates: 4.

The published convention (1 − `gate_error` per gate, readout, no idle) would give about 0.94.
The difference is the model choice, not new information.

What a reader can take from this: under the model, about 8% of shots would contain at least
one modeled error, and the largest part comes from readout. What a reader cannot take: that
92% of shots will give the right answer on the device. Published comparisons found results on
hardware lower than products like this, by more for circuits with more two-qubit gates.
Crosstalk, drift and the other omitted effects are not in the number. Whether the number tells
you more than "this circuit has 4 two-qubit gates" is what stage 2 of the validation tests.

**What it does not show.** Whether to run the circuit, which seed or layout to choose, or
whether a calibration is too old. Ages are in `qivot snapshot ages`, and that report never
includes this number.

## Sub-steps (deferred, unscheduled)

Moved to the deferred backlog on 2026-12-26 (Q10), until a user asks for a pre-run estimate.
Each needs its own approval when scheduled; M1.6g also needs approval of any hardware use.

1. **M1.6f: core and offline validation.** The schedule from transpiled OpenQASM 3 (inside
   `compare/footprint.py`, ADR 0004), the model, the gap rules, offline tests on the fixture,
   and the stage 1 script under `experiments/`, committed before it runs. No command.
2. **M1.6g: hardware validation.** The stage 2 script, committed before any job, then the
   sessions, only after the user's approval of the device, the sessions and the QPU time cap.
   Results in this ADR's Findings, with the keep/drop outcome.
3. **M1.6h: the command**, only if M1.6g keeps the method: `qivot snapshot no-error`, text and
   JSON, docs and a live check by the user. If M1.6g drops it, M1.6h is not done, and the
   two-qubit count alone may be proposed for the footprint reports in its own step.

## Consequences

- **Good:** the number is defined as a probability within a stated model, with every gap
  visible and no invented uncertainty.
- **Good:** the decision to release depends on a test fixed in advance, against the simplest
  alternative.
- **Cost:** a schedule, a model and two validation stages, one of them on paid hardware time.
- **Cost:** even labeled, a number between 0 and 1 will be over-read. The wording and the
  printed count reduce that; they do not remove it.
- **Known gap:** Qivot's schedule is not the provider's. Idle time can differ from the real one.
- **Revisit when:** a user asks for a pre-run estimate (the trigger to schedule M1.6f), IBM
  changes how `gate_error` is measured or publishes layered or simultaneous error rates,
  another provider is added, or stage 2 is done.

## Open questions

The recommendations as proposed. The answers are in "Decisions of 2026-12-26" below.

| # | Question | Recommendation |
|---|---|---|
| Q1 | Name of the quantity and command | "Modeled no-error probability", `qivot snapshot no-error`. |
| Q2 | Pauli conversion (1.5·r, 1.25·r) or the literature's 1 − r | The conversion, with the literature product in JSON as `esp_convention_product`. |
| Q3 | Include the idle term in version 1 | Yes. Stage 2 also reports E without it (descriptive), so its effect is visible. |
| Q4 | Offer a partial product when inputs are missing | No, not in version 1. |
| Q5 | Spread over stored snapshots | Later version, labeled as variation of the provider's values, not uncertainty. |
| Q6 | Keep/drop thresholds (M1 lower bound > 0 and point ≥ 0.4; M2 interval above 0) | As proposed; to be confirmed before the stage 2 script is committed. |
| Q7 | Noise models built in an experiment script (stage 1, checks B and C) | Allow, confined to `experiments/`. |
| Q8 | Stage 2 execution path | An experiment script using `qiskit-ibm-runtime` directly, not a product feature; the product's live hardware execution stays in the backlog. |
| Q9 | Stage 2 device, sessions and QPU cap | `ibm_fez`, 3 sessions within 14 days, a cap of 180 s; decided by the user at M1.6g. |
| Q10 | Build at all | Yes, behind the gate: M1.6f, then M1.6g with approval, then M1.6h only if kept. |
| Q11 | Hub entry | Not in version 1. |

## Decisions of 2026-12-26

The user accepted this ADR on 2026-12-26 and answered its open questions. The decision sections
above are amended in place; this section records the answers and the amendments.

| # | Answer |
|---|---|
| Q1 to Q5, Q7, Q8, Q11 | As recommended. |
| Q6 | Thresholds as proposed (M1 interval's lower end above 0 and point value at least 0.4; M2 interval above 0), with amendments c and d. |
| Q9 | `ibm_fez`, 3 sessions within 14 days and a 180 s cap are a proposal only. No hardware use is approved. |
| Q10 | The design is accepted. M1.6f, M1.6g and M1.6h move to the deferred backlog, unscheduled, until a user asks for a pre-run estimate. M1.6 is complete with M1.6e. |

Amendments, applied in section 6:

- **a. No QFT family.** The QFT is replaced by a layered random Clifford circuit with 8 layers.
  On a linear chain the QFT needs routing, which the layout rule excludes (8 qubits, `qiskit`
  2.6.3: 68 `cz` all-to-all and 179 on a line, as found by the user; 68 and 173 on a recheck on
  this branch at optimization level 1, seed 7). Only Clifford circuits are tested.
- **b. Random Pauli layer.** A seeded random Pauli layer sits between C and C†, between two
  barriers, so that coherent errors do not simply cancel. For Clifford circuits the ideal
  output is still one known bitstring, computed for each circuit before any data. Stage 1
  checks B and C use the same circuits.
- **c. M1 bootstrap over circuits.** The interval resamples the 9 logical circuits as
  clusters, each with its 3 session groups, not the 27 groups: the same circuits and chains
  repeat across sessions.
- **d. Count baseline fitted as R = A·exp(−b·C).** It has the same number of fitted parameters
  as the estimate's fit, and a straight line would handicap the count. M1 is also reported,
  descriptively, for readout error alone and for the published product, and Findings says
  whether either does as well as the full model.
- **e. Two-sided offline check.** Check B is one-sided, so an estimate far too low would still
  satisfy it. Check D, a direct Monte Carlo of the modeled fault events, must agree with the
  estimate on both sides.
- **f. Plausibility of the rule.** An outside simulation of this plan, on the
  `ibm_fez` fixture with assumed noise levels, kept an estimate without information about 1%
  of the time and a useful one about 98%. The noise levels were assumed: this is a
  plausibility check, not a guarantee.

Also decided on 2026-12-26: ADR 0011 section 10 gets a dated pointer to this ADR, and in the
interactive hub, Backspace in the expanded output view returns to the menu, as on the
comparison screen (built on the same branch).
