# ADR 0013: Alerts: user-defined checks

- **Status:** Accepted
- **Date:** 2026-12-26 (proposed; revised the same day after the user's first review, which
  extended the rank method to k candidate runs and settled Q2, Q3, Q8 and Q9; accepted the
  same day with amendments a to f; see "Review of 2026-12-26" and "Acceptance of
  2026-12-26")
- **Milestone:** M2 (`PLAN.md`). Written in M2-design on branch `docs/m2-alerts-design`,
  accepted in M2a on branch `feat/m2a-check-calibration`. It replaces the two M2 design
  inputs of `PLAN.md` (the meaningfulness policy and `qivot test --baseline`), which were
  removed on acceptance.

## Plain-English summary

You write down, once, a condition you want to hear about, in a small text file that you keep
in version control next to your code. For example: "tell me when my two newest runs, made at
least 20 hours apart, both have a GHZ probability below every one of my 19 reference runs,
and more than 0.02 below their average", or "tell me when any `cz` gate my circuit uses
reports an error above 0.01", or "tell me when the `T1` values of my qubits are more than 48
hours old". Every number in the file is yours. Qivot ships no limits and suggests none.

Then you run `qivot check <FILE>` as often as you like, by hand, from cron or in CI. It reads
only what is already in your Qivot store. It runs nothing, and it never connects to the
network. For each condition it answers one of three things, with the numbers behind the
answer:

- **condition met**,
- **condition not met**, or
- **could not be evaluated**, with the reason: a run is missing (named by its ID), fewer
  recent runs exist than the condition asks for, the data is older than the age you allowed,
  the runs differ in a way that makes the arithmetic meaningless, or your groups are too
  small for the false-alarm rate you asked for.

"Could not be evaluated" is never treated as "not met". The exit code tells a script which of
the three happened, so the script decides what to do: Qivot itself sends no email and no
message. The first lines of the output always say how many checks gave each answer, and
which.

A condition on results is always checked against a **group** of reference runs (the baseline
group), never against one run, since one run can be high or low by chance (Context, M1.1v
addendum). You choose how many new runs (k, the candidate runs) must agree. The condition is
met only if every one of the k candidate runs lies beyond every run of the group and beyond
the shift you wrote. If nothing changed, the chance of that is 1 in C(n + k, k) for n
reference runs: 1 in 20 for 19 reference runs and one candidate, 1 in 210 for 19 reference
runs and two candidates. A run that differs from the group's average by more than your shift,
but no more than the group's own runs differ from one another, does not meet it.

Qivot reports whether your condition was met. It does not say why a value moved, whether a
result is good, or which device to use.

## Context

A user wants to state a condition once, check it repeatedly, and be told when it is met,
without being misled by ordinary sampling variation. Until now, Qivot compares exactly two
records (`qivot compare`, `qivot snapshot compare`, `qivot snapshot compare-run`) or reports
ages (`qivot snapshot ages`), and leaves every reading to the user.

`PLAN.md` gave M2 two inputs: the meaningfulness policy, with the M1.1v-addendum's finding
that a baseline should be a population of runs, and `qivot test --baseline` from the old
backlog. This ADR decides what M2 builds of them.

### Fixed requirements (from the step prompt)

1. The user writes every limit. Qivot ships no default limits and suggests none.
2. A check of results compares a candidate with a group of baseline runs, never one run.
3. Missing, too old or insufficient data is its own outcome, never "condition not met".
4. Rule 8 wording applies: the output reports whether the stated condition was met, with the
   numbers behind it, and none of the rule 8 words.
5. The core stays provider-neutral. A check reads stored records only: no network call, no
   workload run.
6. Runs that share a seed are not independent; the existing shared-seed guard applies within
   the group and between the group and the candidates.
7. The output never says what produced a difference.

### What the experiments found

- **One baseline run misleads (M1.1v addendum, finding 2,
  `docs/experiments/2026-10-repeated-sampling.md`).** At optimization level 2, every run was
  compared with one baseline run. That baseline drew a GHZ population of 0.921 (SE 0.0085);
  the other 29 runs averaged 0.9045, so 27 of 29 differences were negative, and seven had
  |diff| > 1.96 × SE. The five runs with the baseline's own transpiled circuit still differed
  from it, by sampling alone. Sharing one baseline also made the pairs dependent on each
  other.
- **Between-run variation exists even on a static simulator (addendum, finding 3).** Across
  all 90 runs, the GHZ population had a standard deviation of 0.012 against a binomial
  standard error of 0.0094 at 1000 shots. If the two are independent, the excess is about
  √(0.012² − 0.0094²) ≈ 0.0075 between runs, from compilation alone. Real hardware adds
  drift between and within jobs, which Qivot has not measured.
- **Shared simulator seeds correlate samples (M1.1v, finding 1).** Runs with the same
  simulator seed and nearly identical circuits gave p-values of 0.62 to 0.99 (median 0.92),
  and with identical circuits, identical counts (P4). This produced the shared-seed guard
  (M1.1c).
- **Pooled counts sit at the edge (M1.1v, finding 2).** Merging each group's 10 runs into
  10000 shots gave a p-value whose position relative to 0.05 depended on the resampling
  seed (0.0415 to 0.0625). Pooling also discards the between-run spread (section d).

### Facts from the code

Checked on 2026-12-26 against `main` at `244cdae`. No store was opened.

- **Distribution gate.** `compare_distributions` (`src/qivot/compare/distribution.py`) makes
  two runs comparable only when both succeeded, the logical OpenQASM 3 text is identical
  (`ComparisonPolicy.distribution_requires_identical_logical_qasm3`), the provider is the
  same (bit order), the classical registers are the same and there is one, the bitstring
  widths agree, and neither footprint is dynamic. Section b reuses these rules for a group.
- **Shared-seed guard.** `shared_simulator_seed(baseline, candidate)` in the same file
  returns the seed two runs share when both ran on backends with `Backend.is_simulator` true
  and both have the same non-null `ExecutionConfig.seed_simulator`; otherwise `None`.
  Unseeded runs (seed `None`) are never treated as sharing. Under
  `ComparisonPolicy.sampling_floor_requires_distinct_simulator_seeds`
  (`src/qivot/domain/comparison.py`), `compare_distributions` then withholds the TVD sampling
  floor, and `compare_observables` (`src/qivot/compare/observables.py`) withholds the
  Newcombe interval and sets `difference_unavailable_reason`. Section "Shared seeds" applies
  the same function to every pair of the n + k runs.
- **Observable counts.** `bitstring_set_counts(counts, bitstrings)` in
  `src/qivot/compare/observables.py` returns (k, n) for one run, counting a bitstring never
  observed as 0. `ObservableSpec` (`src/qivot/domain/comparison.py`) holds a name, sorted
  unique bitstrings, an optional `classical_register` and `bit_order`. A check reuses both.
  (In this ADR, k without further qualification is the number of candidate runs, not the
  count `bitstring_set_counts` returns; that count is written as a run's count of 1000.)
- **Two-run statistics only.** `tvd_sampling_floor` (`src/qivot/compare/sampling.py`) tests
  H0 "both runs sampled one shared distribution" with the pooled plug-in estimate, and
  `wilson_interval` and `newcombe_difference` (`src/qivot/compare/proportions.py`) describe
  sampling within runs. None of them has a term for variation between runs (section d).
- **Ages report.** `FootprintAgeService.ages(snapshot_id, footprint_run_id, as_of)`
  (`src/qivot/services/footprint_age_service.py`) returns a `FootprintAgeReport`
  (`src/qivot/domain/ages.py`) whose `AgeGroup`s (resource kind, operation, parameter) hold
  `AgeEntry` values with `value` and `unit` as the provider gave them (None when unavailable,
  never 0), `measured_at` and `age_at_as_of`, plus `not_reported` resources and
  `oldest_at_as_of`. Non-measurements are excluded through `NON_MEASUREMENT_PARAMETERS`, and
  fake runs are accepted only for their mapped device through `FAKE_DEVICE_SOURCES`
  (`src/qivot/adapters/qiskit_ibm/calibration.py`). Calibration conditions read this report.
- **Stores.** `RunRepository.list_runs` (`src/qivot/core/ports.py`) returns `RunListItem`s
  newest first, with `run_id`, `created_at`, `status`, `workload_name` and `backend_name`,
  without loading records; `RunRepository.get` loads one. `SnapshotRepository.captures`
  returns a snapshot's captures with their `method` (`live_capture` or `historical_lookup`).
- **Selectors move.** `resolve` (`src/qivot/core/selectors.py`) resolves `latest~N` and ID
  prefixes against the store as it is now, so the same text can name another run tomorrow.
- **Tags.** `Run.tags` (`src/qivot/domain/run.py`) is set by `qivot run --tag key=value`
  (`_parse_tags`, `src/qivot/cli/app.py`).
- **Identifiers.** `hash_json` (`src/qivot/core/hashing.py`) gives deterministic
  `sha256:` identifiers, as `comparison_id` (`src/qivot/services/compare_service.py`) does.
- **Exit codes** are a contract (`docs/architecture.md`, "CLI exit codes"): 0 for success, 1
  for an error that reaches `main()`, a selector that matches nothing or a damaged store, 2
  for usage errors. No command uses another code.

## Decision

### a. Which kinds of condition come first

| Kind | What the user writes | What it needs |
|---|---|---|
| Named observable | A bitstring set (as `qivot compare --observable`), a baseline group, the number of candidate runs, a direction, a shift and a false-alarm rate | The group method (sections b to e) |
| Result distribution | A limit on a distance (TVD) between the candidates and the group | The group method and a distance with a group reference |
| Calibration value | A parameter of the resources a stored run used, a unit and a limit | The ages report's values; no statistics |
| Calibration age | A parameter of those resources and a largest age in hours | The ages report's ages; no statistics |

**Recommendation: three kinds in M2, in two families.** First the two calibration kinds,
which come from one report (`FootprintAgeReport`) and one evaluator, need no statistics, and
make the file, the command, the outcomes and the exit codes useful on their own. Then the
named observable, the one result condition M2 needs: it is the workload's own figure of merit
(M1.2), and the GHZ population of the M1.1v experiments is one. If a smaller set is wanted,
drop the calibration value first; the age is the condition the ages report already prepares.

**Not in M2: the result distribution.** A distance over the whole distribution is dominated
by rare error outcomes ("Pivot rationale" in `PLAN.md`), and the M1.1v experiments found that
compilations differ mostly in where rare outcomes land. A group version is possible with the
same rank method (the distance of each run to the pooled counts of the others is
exchangeable under no change), but what "met" would mean for a user is unclear. Deferred
until a user asks for it.

### b. The baseline group: definition, how it stays fixed, and what its runs share

**Definition.** A group is an explicit list of full run IDs in the check file
(`baseline_runs`). Selectors and ID prefixes are refused in the file (exit 2), since
`resolve` reads the store as it is now, and `latest~3` or a prefix can name another run later.
The group's identity is `group_id`, `hash_json` of the sorted IDs, printed with every
outcome. The group changes only when the file changes, and a version-controlled file shows
who changed it and when. A listed run that is not in the store makes the check "could not be
evaluated", with a message naming the missing ID ("baseline run 01JEXAMPLEBASE000000000007 is
not in this store").

Alternatives:

- *A tag* (`qivot run --tag baseline=ghz`). Rejected: any later run with the same tag would
  join the group without an edit to the file, so the same file would check against another
  group.
- *A query* (the last N runs of a workload). Rejected for the same reason: it moves with the
  store.
- *A copy of the group's counts in the file.* Rejected: it duplicates stored records, and the
  file could then disagree with the store.

**What the runs share.** Each property of an observable check is in one of two classes.
Required properties make the arithmetic meaningful and keep rule 8 (one physical resource
set, one bit order). If one differs, the check is not evaluated, with a reason naming the
property and the runs. Reported properties may vary; the output lists which ones vary within
the group and which the candidate runs differ in, so the reader sees what the group counted
as ordinary variation and what the candidates changed.

| Property | Within the group | Among the k candidate runs | Group and candidate runs |
|---|---|---|---|
| Status `succeeded`, with counts | required | required | required |
| Provider (bit order) | required, same | required, same | required, same |
| Backend name | required, same | required, same | required, same (rule 8: another device is not a change of this one) |
| Workload name (as recorded) | required, same | required, same | required, same (used to find the candidates) |
| Logical circuit (OpenQASM 3 text) | required, identical | required, identical | required, identical (decided 2026-12-26: a rewritten circuit is not checkable in M2) |
| One classical register, same name and bitstring width | required | required | required |
| Shots | required, equal | required, equal | required, equal (section d) |
| Static circuit (footprint not dynamic) | required | required | required |
| Simulator seed | distinct across all n + k runs (section "Shared seeds") | distinct across all n + k runs | distinct across all n + k runs |
| Created at or before `as_of` | required | required | required |
| Workload source hash | reported | required, same (amendment d) | reported |
| Recorded Python and package versions | reported | required, same (amendment d) | reported |
| Compile settings apart from the transpiler seed | reported | required, same (amendment d) | reported |
| Transpiler seed and transpiled OpenQASM 3 hash | reported | reported | reported |
| Git commit | reported | reported | reported |
| Backend calibration snapshot of the run | reported | reported | reported |

The reported class holds what a user may want to vary on purpose: a new compiler setting, a
new package version or a code change that leaves the logical circuit as it was are what a CI
check is for, and a group spread over several compilations, days or calibrations defines that
spread as ordinary.

**Candidate runs must match each other (amendment d, 2026-12-26).** The k candidate runs
need the same workload source hash, the same recorded Python and package versions and the
same compile settings apart from the transpiler seed. Otherwise the check could not be
evaluated, and the message names what differs and the runs that differ. The candidates may
still differ from the group in these properties, and the output reports it. So the k
candidate runs always show one version of the workload, its environment and its compile
settings, and a candidate of a changed commit is never ranked together with a run of the
commit before it.

**A rewritten circuit is not covered.** Comparing a candidate whose logical circuit differs
from the group's (a refactored or re-decomposed circuit with the same observable) is not
checkable in M2: the check is not evaluated, with the reason that the logical circuit
differs. A user who rewrites the circuit starts a new group. Comparing a rewritten circuit
with a baseline group is a backlog item (`PLAN.md`).

**Shots.** The method compares per-run values, which is valid only if every run's value has
the same sampling spread. Equal shots guarantee that for one underlying distribution; unequal
shots would make a candidate more or less spread than the group whatever happened to the
device.

**Calibration conditions need no group.** They compare one reported value or age with a
limit, not a result with earlier results. Their footprint comes from one stored run, named
by full ID (`footprint_run`), and their snapshot is the snapshot of the named device with the
newest live capture at or before `as_of` (section j). A footprint run on a fake backend is
accepted only for its mapped device, with the presence check (ADR 0011, amendment b).
Snapshots reached only by historical lookup are never used: their capture time is a request
time (ADR 0011, section 1). A `footprint_run` that is not in the store makes the check "could
not be evaluated", naming the missing ID.

**The footprint is fixed (amendment c, 2026-12-26).** A calibration check watches the
physical qubits and gates of the named `footprint_run`, the same ones at every evaluation.
Every evaluated calibration check prints the footprint and the run it comes from. A later
compilation of the workload that uses other qubits is not followed; the user names a new
footprint run in the file (limitation 8).

### c. The smallest group, and what n and k support

**The rate of the rule.** The condition (section d) asks that all k candidate runs lie beyond
every one of the n group runs. If nothing changed, the chance of that is at most
1/C(n + k, k) in one direction, and 2/C(n + k, k) for `either`. The user writes the largest
rate they accept (`false_alarm_rate`); the check is evaluated only if the rule's rate is at
most that. Otherwise it is "could not be evaluated": "with 13 baseline runs and 2 candidate
runs, the chance of meeting the condition with nothing changed is 1/105 = 0.0095, above the
stated rate 0.005". Qivot sets no other floor on n or k (Q4).

**Smallest group n for a stated rate**, one direction / either direction:

| Stated rate | k = 1 | k = 2 | k = 3 |
|---|---|---|---|
| 0.10 | 9 / 19 | 3 / 5 | 2 / 3 |
| 0.05 | 19 / 39 | 5 / 8 | 3 / 5 |
| 0.02 | 49 / 99 | 9 / 13 | 5 / 7 |
| 0.01 | 99 / 199 | 13 / 19 | 7 / 9 |
| 0.005 | 199 / 399 | 19 / 27 | 9 / 12 |

**The trade-off between n and k.** Normal-model values: per-run values normal with standard
deviation σ (sampling and between-run variation together), each candidate's mean lowered by
Δ, shift 0, one direction. The four rows the user gave were simulated by the user and
computed again here by numerical integration (0.847, 0.678, 0.783 and 0.733 at 3σ); the
other rows were computed here only. All are to be checked again in the validation plan (V3);
none is a measured value.

| n | k | Runs to keep | Rate with nothing changed | Δ = 1σ | 2σ | 3σ | 4σ |
|---|---|---|---|---|---|---|---|
| 19 | 1 | 20 | 1/20 = 0.05 | 0.23 | 0.56 | **0.85** | 0.97 |
| 99 | 1 | 100 | 1/100 = 0.01 | 0.08 | 0.32 | **0.68** | 0.91 |
| 13 | 2 | 15 | 1/105 ≈ 0.0095 | 0.10 | 0.42 | **0.78** | 0.96 |
| 19 | 2 | 21 | 1/210 ≈ 0.0048 | 0.07 | 0.35 | **0.73** | 0.94 |
| 9 | 2 | 11 | 1/55 ≈ 0.018 | 0.15 | 0.49 | 0.83 | 0.97 |
| 6 | 3 | 9 | 1/84 ≈ 0.012 | 0.13 | 0.47 | 0.82 | 0.97 |
| 9 | 3 | 12 | 1/220 ≈ 0.0045 | 0.08 | 0.38 | 0.76 | 0.95 |

Reading it: more candidate runs buy a far lower rate for far fewer runs kept (15 runs at
about 0.01 with k = 2, against 100 with k = 1), at three costs. A change must last for all k
candidate runs, so a change that touches one run only can never meet a k ≥ 2 condition. A
condition can be met only after k runs, at least (k − 1) × the minimum spacing after the
change began. And the rate holds only if the candidate runs are exchangeable with the group,
which runs made close together may not be (section "Candidate runs made close together").

At 1000 shots and a value near 0.9, sampling alone gives σ ≈ 0.0095; with between-run spread
of the same size, σ ≈ 0.013, so 3σ ≈ 0.040.

**k is a required key with no default.** The table is in this ADR for the user's choice.
Command output prints the rule's rate and the user's stated rate, and never proposes a value
of n, k, the shift or the rate.

A group also supports nothing about variation it does not contain. Nineteen runs made in one
afternoon say nothing about day-to-day drift: the output prints the group's first and last
creation times, so the reader sees what it spans. A group of 3 or 5 runs, which k = 2 or 3
allows at a rate of 0.05 or 0.10, spans very little (Q4).

### d. The statistical method

The method must allow for variation between runs, not only sampling within a run.

| Option | Allows for between-run variation | Assumes | Smallest group at 0.05, one candidate, one direction |
|---|---|---|---|
| 1. Pool the group's counts, test the candidate against them (Newcombe interval or the TVD sampling floor) | No | Every run sampled one distribution | 1 |
| 2. Per-run values, normal prediction bound (t with n − 1 degrees of freedom, from the group's mean and standard deviation) | Yes, through the spread of per-run values | Normal tails for between-run variation | about 3, with very wide bounds |
| 3. Per-run values, rank of the candidates among the group | Yes, through the per-run values themselves | Exchangeability: under no change, each candidate is one more draw like the group's runs | 19 (5 with two candidates) |
| 4. Random-effects model (beta-binomial, estimate the between-run variance) | Yes, through a fitted variance | A model shape, and a variance estimated from few runs | about 5 |
| 5. Bootstrap the group's runs | Yes | Enough runs for tails at the rate | about 20, with Monte Carlo error |

**Why pooling counts is not acceptable.** Pooling treats the group as one large sample. Its
variance then holds sampling alone, p(1 − p)(1/m + 1/(nm)) for m shots per run, while the
real variance of "candidate minus group mean" is (σ_s² + τ²)(1 + 1/n), with σ_s² the
per-run sampling variance and τ² the between-run variance. Every bound comes out too narrow
by the factor √(1 + τ²/σ_s²), and the stated rate no longer bounds false alarms. Worked
example, one-sided test, p ≈ 0.9, 1000 shots (σ_s ≈ 0.0094), group of 19:

| Between-run spread τ | Stated rate 0.05 becomes | Stated rate 0.01 becomes |
|---|---|---|
| 0 | 0.050 | 0.010 |
| 0.0075 (the M1.1v addendum's excess, compilation alone) | about 0.099 | about 0.034 |
| 0.010 | about 0.129 | about 0.055 |
| 0.020 | about 0.240 | about 0.159 |

Pooling would be acceptable only where τ = 0 is known. A group cannot show that, and on
hardware drift makes it untrue. Pooling stays acceptable for what it does today: the sampling
floor and the Newcombe interval describe sampling between two runs, and `qivot compare` says
so in its limitations.

**Decision (user, 2026-12-26): option 3, the rank method, extended to k candidate runs.**
Option 2, the normal prediction bound, stays a recorded alternative (below).

**The rule.**

- Per run i of the group: its count from `bitstring_set_counts(...)` out of m shots, and the
  value `x_i` = count/m (`calculated`). Each candidate run j gives its count and `y_j`.
- For direction `below`, the condition is **met** when, for every one of the k candidate runs:
  its count is strictly below the count of every group run, and `y_j − mean(x_1 … x_n)` is
  below `−shift`; and the rule's rate 1/C(n + k, k) is at most the stated
  `false_alarm_rate`. For `above`, strictly above every group run and above `+shift`. For
  `either`, all k below in that sense, or all k above; the rule's rate is then
  2/C(n + k, k).
- **Not met** otherwise, once every rule of sections b, "Shared seeds" and j holds.
- Equal shots let the comparison use the integer counts, so every machine decides a tie the
  same way. The shift is compared exactly: the value read from the file is converted to a
  decimal through `str()` and compared with `fractions.Fraction` arithmetic on the integers,
  so a difference exactly at the shift is decided the same way, not met, on every machine.

**Why the rate is 1/C(n + k, k), in plain English.** Put all n + k values in order, lowest
first. If nothing changed and the runs are exchangeable, the labels "group" and "candidate"
are spread over the n + k places at random: every choice of which k places hold the
candidates is equally likely. There are C(n + k, k) such choices, the number of ways to pick
k places out of n + k. The condition asks for exactly one of them: the candidates hold the k
lowest places, in any order among themselves. So, with no ties, its chance is
1/C(n + k, k). With k = 1 this is 1/(n + 1). Checked values: n = 19, k = 1: C(20, 1) = 20,
rate 0.05. n = 99, k = 1: C(100, 1) = 100, rate 0.01. n = 13, k = 2: C(15, 2) = 105, rate
1/105 ≈ 0.0095. n = 19, k = 2: C(21, 2) = 210, rate 1/210 ≈ 0.0048. Nothing in this argument
assumes a distribution shape, a sampling model or a value for τ. The shift can only make the
condition rarer.

**Ties.** A candidate whose count equals a group run's count is not beyond that run, so a tie
between a candidate and the group counts against meeting the condition. Ties can therefore
only lower the chance, and the rate stays at most 1/C(n + k, k). Ties among the candidates
themselves do not matter: the rule asks only that each lies beyond every group run. Counts
repeat when shots are few or the value is near 0 or 1, so there the true rate can be well
below 1/C(n + k, k); the validation plan measures by how much.

**Other rules for k runs.** All rules below use the same exchangeability and compare the
candidate set with the group.

| Rule | Rate with nothing changed | For | Against |
|---|---|---|---|
| A. All k beyond every group run (recommended) | exactly 1/C(n + k, k), one arrangement | Each candidate must stand on its own: one odd run cannot meet the condition; simple to state and to print ("2 of 2 candidate runs below every baseline run") | Uses only the most extreme arrangement, so a stated rate above 1/C(n + k, k) is not used to the full |
| B. Rank sum of the k candidates among the n + k runs (Wilcoxon-Mann-Whitney, exact) | any multiple of 1/C(n + k, k) up to the stated rate | Uses the whole stated rate; more detection for k ≥ 3 at moderate shifts | One candidate far below and one inside the group can meet it together; harder to state. At rates below 2/C(n + k, k) it admits only rule A's arrangement, so for the rates of section c's table it is the same rule |
| C. Mean of the k candidates against the group, exact over all C(n + k, k) splits | as B | Uses magnitudes, not only order | One extreme run can carry the mean on its own, which is what k candidates are meant to guard against |
| D. At least j of the last k beyond the group | a sum over arrangements | Tolerates one ordinary run among the k | Two parameters to explain; the rate is harder to read |

**Recommendation: rule A.** It is the rule the user asked for, its rate is exact and printed
as one number, and it keeps the reason for asking for k runs: a single high or low run never
meets the condition. Rule B is the natural extension if users ask to use a stated rate to the
full with k ≥ 3; it would be a new method version.

**Context printed beside it, never used for the outcome:** the group's mean, median, minimum
and maximum; the standard deviation of the per-run values; and the binomial standard
deviation at the group mean for m shots (both `calculated`). Their ratio shows how much of the
group's spread is sampling alone, without Qivot calling it anything.

**Option 2 as a recorded alternative.** A normal prediction bound would allow smaller groups
(10 runs could give a rate of 0.01 with one candidate), but the rate it claims holds only if
between-run variation has normal tails, which Qivot has never measured on hardware; a
drifting device can have heavier ones. Rule A needs larger groups or more candidate runs and
in exchange claims nothing it cannot keep. Evidence that would reopen option 2: repeated
hardware runs of one workload over at least two weeks (for example 50 or more) whose
per-run values show no trend and whose lowest and highest values lie where a normal
distribution puts them; or users who cannot keep the groups and candidate runs rule A needs.
Option 2 would then be a second method, labeled with its assumption, never a silent
replacement.

### Candidate runs made close together

The rate of rule A holds only if the k candidate runs are exchangeable with the group's runs.
Runs made close together can share the same device conditions (one calibration, one drift
episode, one queue slot), so their values move together, while the group's runs, spread over
days, do not share them. Then the candidates sit together beyond the group more often than
1/C(n + k, k). Normal-model values, with a fraction of each candidate's variance shared
between the two candidates and the group's runs independent:

| n, k | Nothing shared | A quarter shared | Half shared |
|---|---|---|---|
| 13, 2 | 0.0095 | about 0.016 | about 0.025 (the user's simulation: about 0.024) |
| 19, 2 | 0.0048 | about 0.0089 | about 0.015 |

**Required key `candidate_min_spacing_hours`.** For k ≥ 2 the file must state the shortest
time between two candidate runs, in whole hours, or the string `"no_limit"`, written out. It
is refused for k = 1, where it would do nothing (exit 2). Spacing reduces shared conditions
only as far as the device's conditions change within that time; Qivot cannot check that,
and the limitations say so. The spacing used and the creation times of the candidates are
printed.

### Shared seeds (requirement 6)

The check applies `shared_simulator_seed` (`src/qivot/compare/distribution.py`) to every pair
of the n + k runs: group with group, group with candidate, and candidate with candidate.

- **Any pair sharing a simulator seed** on simulator backends makes the check not evaluated,
  naming each shared seed and its runs. Two such runs are not two draws: with the same
  transpiled circuit they give identical counts (M1.1v P4), and with nearly identical
  circuits strongly correlated ones (M1.1v, finding 1). Within the group, the group looks
  narrower than independent runs; between the group and a candidate, the candidate follows
  that group run (the M1.1v between-group diagonal); between two candidates, they move
  together, as in "Candidate runs made close together".
- **Unseeded runs** (seed `None`) draw fresh randomness, so they never count as sharing, as in
  the existing guard. Transpiler seeds may be shared: they fix a compilation, not a sample.
- **No switch.** `ComparisonPolicy.sampling_floor_requires_distinct_simulator_seeds` can turn
  the guard off for comparisons; checks have their own policy (`qivot.check.v1`) in which the
  rule is fixed.
- **Hardware runs** have no simulator seed, so the guard does not apply. Their independence is
  assumed and cannot be checked by Qivot; runs in one session can share drift. The output
  says so in its limitations and prints the group's time span and the candidates' times.

### e. False alarms over repeated checks and over many checks

A false alarm here is "condition met" for an observable check when nothing changed.

- **One check, one evaluation:** at most the rule's rate, 1/C(n + k, k) in one direction
  (section d).
- **Many checks in one file:** the chance that any of them is met with nothing changed is at
  most the sum of their rules' rates (the union bound). The output prints this sum, and the
  sum of the stated rates, for every evaluation of the file. Qivot applies no automatic
  correction: a Bonferroni split would change rates the user wrote and change every group's
  minimum size behind the user's back. A user who wants a file-wide rate writes the parts in
  each check.
- **Repeated evaluations, and runs reused between them.** With one new run a day and a daily
  check, the k candidates of successive evaluations overlap: with k = 2, today's evaluation
  uses today's and yesterday's runs, and tomorrow's uses tomorrow's and today's. Each
  evaluation still has a chance of at most the rule's rate, so the expected number of false
  alarms over D evaluations is still at most D times the rate; reuse does not change the
  expectation. It changes the pattern: a run that lies low by chance appears in up to k
  successive evaluations, so "met" outcomes with nothing changed tend to come together, and
  the count from one year to the next varies more. Evaluations with disjoint candidate sets
  (a check every k days, or k new runs per evaluation) do not share runs. Worked example,
  daily for 365 days, one direction, a new run each day:

  | File | Per evaluation | Expected per year with nothing changed |
  |---|---|---|
  | 1 check, n = 19, k = 1 | at most 0.05 | about 18 |
  | 1 check, n = 99, k = 1 | at most 0.01 | about 3.7 |
  | 1 check, n = 13, k = 2 | at most 0.0095 | about 3.5 |
  | 1 check, n = 19, k = 2 | at most 0.0048 | about 1.7 |
  | 3 checks, n = 19, k = 1 each | at most 0.15 (0.143 if independent) | about 55 |
  | 3 checks, n = 13, k = 2 each | at most 0.029 | about 10 |

  These hold only if the candidates are exchangeable with the group; with shared conditions
  between candidates (previous section), the k = 2 rows can be two to three times larger.
- **A fixed group makes false alarms cluster.** Every day's candidates are ranked against the
  same group, so the days are not independent. For a group of 19 and one candidate, the
  false-alarm rate given the group is the chance that a new run falls below that group's
  lowest run, which varies from group to group as a Beta(1, 19) distribution: half of all
  groups give at most 0.036 per day (about 13 days a year), and one group in ten gives at
  least 0.114 (about 42 days a year). The expected count stays 18; an unlucky group shows
  many more. The same holds for k ≥ 2 with smaller numbers; the validation plan (V2) measures
  it.
- **A fixed group with k = 2 (amendment e, 2026-12-26).** Given the group, the rate is p^k,
  where p, the chance that one new run falls below the group's lowest run, varies from group
  to group as Beta(1, n). For n = 13 and k = 2: the average over groups is
  2/((n + 1)(n + 2)) = 1/105; the median group gives about 0.0027 per evaluation; and about
  3.7% of groups (1 in 27) give 0.05 or more, at least 18 outcomes a year with a daily check
  and nothing changed. A group must not be replaced only since its check keeps being met: a
  replacement chosen by its outcomes keeps the groups that give fewer of them, and the stated
  rate no longer holds. Make fresh runs and investigate first; replace a group for a reason
  recorded apart from its outcomes.
- **The same candidates twice are not a new false alarm.** If no new run was made, a daily
  check ranks the same candidates again and repeats its outcome. The output names the
  candidates and their creation times, and `candidate_max_age_hours` (section j) turns old
  candidates into "could not be evaluated".
- **Calibration conditions** have no sampling rate: "met" means the provider reported a value
  or a date beyond the limit. A reported value can cross a limit between re-measurements while
  the device does not change in the same way (M1.5d found a median `T1` coefficient of
  variation of 0.19 to 0.27 across re-measurements, D27). The output says so; Qivot cannot
  separate the two.
- **Not in M2:** sequential methods (CUSUM, "met on j of the last m days" over stored
  outcomes), which need a history of outcomes (section f).

### f. Is a check's outcome stored?

Rule 8 says comparisons are never persisted. A check outcome is a comparison (candidates
against a group, or a value against a limit), so the rule applies to it.

| Option | For | Against |
|---|---|---|
| 1. Not stored; printed and, with `--json`, written to stdout | Rule 8 unchanged; read-only command; nothing to migrate | No history inside Qivot |
| 2. An insert-only table of outcomes in the store | History for sequential methods | Needs an amendment of rule 8; a read command would write; outcomes would depend on past outcomes |
| 3. Appended to a file the user names (`--record PATH`) | History outside the store | A second output channel with its own format and locking; the scheduler's own log does the same |

**Recommendation: option 1, and the conflict does not arise in M2.** Controlling repeated
checks would need a history only for sequential methods, and M2 controls false alarms per
evaluation (section e). Nothing in M2 reads a past outcome. A past outcome can also be
recomputed instead of stored: runs and snapshots are immutable, the group is fixed by the
file, and with `--as-of` the candidates (section j) and the snapshot (the newest live capture
at or before that time) are fixed, so the same file and `--as-of` give the same outcome, byte
for byte in JSON, unless the file changed (its SHA-256 is printed). A later version that
wants sequential control first tries recomputing outcomes over past as-of times; if it still
needs stored outcomes, its own ADR amends rule 8 for check outcomes explicitly, with an
insert-only table.

### g. Where conditions live

| Option | For | Against |
|---|---|---|
| TOML, read with `tomllib` (standard library since Python 3.11; Qivot needs 3.12) | Comments, typed values, arrays of tables; no dependency; read-only parser | No duration or null type |
| JSON (`json`) | Standard library | No comments; awkward to edit by hand |
| YAML | Familiar in CI | Needs a dependency (PyYAML); implicit typing (`no`, `1e3`) |
| A Python file | Flexible | Running a file to read conditions executes code; not data |
| Command-line flags | Nothing to write | Not in version control; long; easy to vary by accident |
| Inside the Qivot store | One place | Not reviewable in version control; a write by a read command |

**Recommendation: a TOML file**, parsed with `tomllib` into frozen Pydantic models with
`extra="forbid"` in `src/qivot/domain/checks.py` (provider-neutral; the architecture test
covers it). Unknown keys, missing keys, wrong types and duplicate check names are usage
errors (exit 2), reported with the key and the check name, before the store is opened. The
file starts with `schema = "qivot.checks.1"`. Every limit is a required key with no default.
A check's `name` starts with a letter or a digit, holds only letters, digits, `.`, `_` and
`-`, and has at most 64 characters, so that the summary lines (`1 met: a, b`) stay
unambiguous (added in M2a, 2026-12-26).
Ages and spacings are whole hours (`*_hours`), 0 or more; where the user wants no limit,
the value is the string `"no_limit"`, written out, never implied by a missing key. Every
number must be finite (amendment b, 2026-12-26): `nan`, `inf` and `-inf`, which TOML allows,
and booleans are refused in every numeric key, with exit 2. Further usage errors:
`candidate_runs` below 1; `candidate_min_spacing_hours` missing when `candidate_runs` is 2 or
more, or present when it is 1; and, when both are numbers, `candidate_max_age_hours` below
(`candidate_runs` − 1) × `candidate_min_spacing_hours`, since no set of candidates could
then qualify.

Complete example, the file of the three examples below (all IDs, names and numbers made up;
none is a suggestion):

```toml
# checks/ghz.toml: conditions for the GHZ-star workload. Kept in version control.
schema = "qivot.checks.1"

[[check]]
name = "ghz-probability"
kind = "observable"
observable = { name = "ghz", bitstrings = ["00000", "11111"] }
baseline_runs = [
  "01JEXAMPLEBASE000000000001", "01JEXAMPLEBASE000000000002",
  "01JEXAMPLEBASE000000000003", "01JEXAMPLEBASE000000000004",
  "01JEXAMPLEBASE000000000005", "01JEXAMPLEBASE000000000006",
  "01JEXAMPLEBASE000000000007", "01JEXAMPLEBASE000000000008",
  "01JEXAMPLEBASE000000000009", "01JEXAMPLEBASE000000000010",
  "01JEXAMPLEBASE000000000011", "01JEXAMPLEBASE000000000012",
  "01JEXAMPLEBASE000000000013", "01JEXAMPLEBASE000000000014",
  "01JEXAMPLEBASE000000000015", "01JEXAMPLEBASE000000000016",
  "01JEXAMPLEBASE000000000017", "01JEXAMPLEBASE000000000018",
  "01JEXAMPLEBASE000000000019",
]
candidate = "newest"                 # the newest runs of the group's workload and backend
candidate_runs = 2                   # k: every one must lie beyond the whole group
candidate_min_spacing_hours = 20     # or "no_limit"; only for candidate_runs of 2 or more
candidate_max_age_hours = 50         # every candidate made within this time before as of
direction = "below"                  # "below", "above" or "either"
shift = 0.02                         # candidate minus group mean, in probability
false_alarm_rate = 0.005             # largest accepted; the rule's rate here is 1/210

[[check]]
name = "cz-error"
kind = "calibration_value"
device = "ibm_example"
footprint_run = "01JEXAMPLEFOOT000000000001"
operation = "cz"                     # omit for a qubit parameter such as T1
parameter = "gate_error"
unit = ""                            # as the provider reports it; compared, never converted
when = "any_above"                   # "any_above" or "any_below"
limit = 0.01
snapshot_max_age_hours = 26

[[check]]
name = "t1-age"
kind = "calibration_age"
device = "ibm_example"
footprint_run = "01JEXAMPLEFOOT000000000001"
parameter = "T1"
older_than_hours = 48
snapshot_max_age_hours = 26
```

**Three-valued outcomes for calibration conditions.** A footprint has several resources, and
some can lack a value (not reported, unavailable, another unit, or no date). The outcome
follows from the known values, and is never decided by an unknown one. The matching
resources are the footprint's qubits, for a check without `operation`, or the footprint's
uses of the named operation, each with its qubits.

- **Nothing matched is never "not met" (amendment a, 2026-12-26).** If the operation matches
  no resource of the footprint, or no footprint resource reports the parameter, the check
  could not be evaluated. The message names the operation and parameter asked for and lists
  the operations and parameters available for that footprint, so a misspelled name shows.
- `calibration_value`, `any_above`: **met** if any usable value is above the limit; **not
  met** if there is at least one matching resource, every matching resource has a usable
  value and none is above; otherwise **not evaluated**, listing each resource without a
  usable value. A usable value is a finite number in the unit the file states. A value in
  another unit is not usable, and the message shows the file's unit and the provider's; a
  text value is not usable and never converted. `any_below` likewise.
- `calibration_age`: **met** if any known `age_at_as_of` of the parameter is above
  `older_than_hours`; **not met** if there is at least one matching resource, every matching
  resource has an age and none is above; otherwise **not evaluated**, listing each resource
  without an age and its reason (ADR 0011, section 5).
- When a condition is met, the resources without a usable value or age are listed too.
- The limits are strict: a value exactly at the limit is neither above nor below it, and an
  age of exactly `older_than_hours` is not older than it. A snapshot whose newest live
  capture is exactly `snapshot_max_age_hours` before `as_of` is still used.
- A parameter that the ages report excludes (`NON_MEASUREMENT_PARAMETERS`) is not evaluated,
  with the exclusion and its source.
- The provider's empty unit is read as no unit (ADR 0011's reader), and the file's `unit = ""`
  means no unit.

### h. Command name and exit codes

**Command:** `qivot check FILE [--as-of TIME] [--json] [--verbose]`. Read-only: both stores
are opened with SQLite `mode=ro`, nothing is written, no workload is loaded and no network
call is made. `--as-of` works as in `qivot snapshot ages` (explicit UTC offset; default now,
to the second, always printed with `as_of_source`).

Names considered: `check` (recommended: says what it does), `alert` (promises a notification
that Qivot does not send), `watch` (suggests a process that keeps running), `test` (section i).

**Exit codes (accepted by the user, 2026-12-26).**

| Code | Meaning |
|---|---|
| 0 | Every check in the file was evaluated, and no condition is met. |
| 3 | At least one condition is met, whatever the other checks gave. |
| 4 | No condition is met, and at least one check could not be evaluated. This includes a run named in the file (baseline, footprint) that is not in the store; the message names the missing ID. |
| 2 | Usage error: the file cannot be read or parsed, a key is unknown, missing or of the wrong type, a value is out of range (a number that is `nan`, `inf`, `-inf` or a boolean, amendment b; a rate outside (0, 1); a bitstring with other characters than 0 and 1, a selector or prefix where a full run ID is required, the key combinations of section g), two checks share a name, or `--as-of` has no offset. Checked before the store is opened. |
| 1 | The store is damaged or has another schema version, or any other error reaches `main()`. Nothing is evaluated. |

0, 1 and 2 keep the meaning they have for every Qivot command; 3 and 4 are new and used by no
other command. One deliberate difference, confirmed by the user: a run ID in the file that is
not in the store makes that check "could not be evaluated" (4), not exit 1 as in `qivot
show`, since missing data is an outcome (requirement 3) and the other checks of the file are
still evaluated.

**Exit 3 with checks that could not be evaluated.** Exit 3 hides whether other checks could
not be evaluated, so both outputs state it first (decided 2026-12-26):

- The **first lines of the text output**, before anything else, give the count and the names
  for each outcome, one line each: `1 met: ghz-probability`, `0 not met`, `2 could not be
  evaluated: cz-error, t1-age`. These lines are printed whenever the file was evaluated
  (exit 0, 3 and 4). With exit 2 (an invalid file or `--as-of`) or exit 1 (a damaged
  store), nothing is evaluated: stdout is empty and the error goes to stderr (corrected in
  M2a, 2026-12-26; the earlier text said "for every exit code").
- The **JSON** has a top-level `summary` object with `met`, `not_met` and `not_evaluated`,
  each `{"count": N, "checks": [names in file order]}`, so a script reads both facts from
  one field: `summary.not_evaluated.count`.

Alternatives: met as exit 1 (as `grep` and `diff`), rejected since 1 already means an error
in Qivot; met as exit 0 ("something found"), rejected since a CI job then stays green exactly
when the user asked to be told; a separate code for "met and some not evaluated", rejected as
one more code for a fact the first lines and `summary` already give.

**Output wording.** Each check prints "condition met", "condition not met" or "could not be
evaluated" (JSON `outcome`: `met`, `not_met`, `not_evaluated`), the condition in the user's
terms, and the numbers behind the outcome, each a `Metric` with its evidence kind, method and
method version: the candidates' and the group's values (`calculated`), the rule's rate
1/C(n + k, k) (`statistical`). Rendered and JSON output contain none of the rule 8 words, nor
`significan`, `verdict`, `caus`, `degrad`, `stale`, `outdated`, `fresh`, `expired`, `trust`,
`alarm` or `healthy`, checked by a test. ("False alarm" is the design's word, in docs only;
the output says "the chance with nothing changed" and "the stated rate".) The output never
says what produced a difference and never proposes a value of n, k, the shift or a rate.

**Calibration output (M2a, 2026-12-26).** Every evaluated calibration check prints the
hardware it watches: the footprint run, its backend and, for a fake, the device it is mapped
to, and the qubits of each matching resource (`gate_error of cz on (0,1) (1,2)`, or `T1 of
qubits 0, 1, 2`); with more than 12, the default text prints the first 12 in sorted order and
how many more `--verbose` lists. Whatever the outcome, it prints the figure on the watched
side: the largest value for `any_above`, the smallest for `any_below`, or the oldest age with
its provider date, each with every resource holding it. When some matching resources have no
usable value or age, the figure is labeled as covering only those that have one. With "met",
every resource beyond the limit is listed as well, unless it is the only one, whose value the
figure already states. The figure is stated as a number, never called close, near or safe.
`--verbose` lists every matching resource with its value, date and age; JSON gives the same
facts in `watched_resources`, `extreme` and `readings`. Counts labeled as resources count
distinct resources: a resource the provider reports twice has two readings, is "not met" only
if every entry is usable, and is "met" if any entry is beyond the limit.

**Limitations, emitted with every evaluation** (in JSON, and in text with `--verbose`):

1. "A check reports whether the condition written in the file was met by stored records. It
   does not say why a value differs, and it does not judge a result."
2. "For an observable check, 'met' means that every one of the k candidate runs lies beyond
   every baseline run and beyond the stated shift from the baseline group's mean. Candidate
   runs within the group's own spread do not meet it."
3. "The chance printed with nothing changed holds only if the candidate runs and the baseline
   runs are exchangeable. Variation from times or conditions none of the baseline runs met is
   not allowed for, and candidate runs made close together can share device conditions the
   baseline runs do not."
4. "Runs on hardware are assumed to be independent; Qivot cannot check this. Simulator runs
   that share a simulator seed are not evaluated."
5. "Calibration values and dates are the provider's, compared with the limit as given, with
   no unit conversion. A reported value can cross a limit between re-measurements while the
   device does not change in the same way."
6. "The chance printed bounds, per evaluation, how often an observable condition is met when
   nothing changed. Over many evaluations and many checks such outcomes add up, and a
   candidate run used in several evaluations makes them come together."
7. "This outcome is not stored."
8. "A calibration check watches the physical qubits and gates of the run named as its
   footprint run. A later compilation of the workload that uses other qubits is not
   followed." (amendment c)

Limitations 2, 3, 4 and 6 are about observable checks and are emitted only when the file has
one; 8 only when it has a calibration check.

**Identity.** `check_report_id` = `hash_json` of the file's SHA-256, `as_of`, the policy
version `qivot.check.v1` and, per check, its group ID and candidate run IDs or snapshot ID.
Method identifiers: `qivot.check.observable_rank` version 1 (rule A with k candidate runs),
`qivot.check.calibration_value` version 1, `qivot.check.calibration_age` version 1. With
`--as-of`, `--json` is byte-identical across invocations. `ComparisonPolicy.version`,
`ENGINE_VERSION`, every golden file and the run and snapshot schemas are unchanged.

### i. What becomes of `qivot test --baseline`

**Decision (user, 2026-12-26): dropped; `qivot check` replaces it.** The name `test`
suggests a result that is accepted or rejected, the reading rule 8 rules out. A single
`--baseline` run is what requirement 2 and the M1.1v addendum exclude. Its use, "tell me in
CI when my change moved the result", is an observable check whose candidates include the run
CI just made. On acceptance of this ADR, `PLAN.md` removes it from the M2 inputs
(`docs/product.md` no longer lists it since the vision update of 2026-12-26).

### j. Choosing the candidate runs, and scheduling with cron or CI

**Choosing the k candidate runs (`candidate = "newest"`).** Eligible runs are the stored runs
with the group's workload name and backend name, not in the group, created at or before
`as_of` and no more than `candidate_max_age_hours` before it, whatever their status. Qivot
takes the newest eligible run, then repeatedly the newest eligible run created at least
`candidate_min_spacing_hours` before the run taken last, until it has k runs. With
`"no_limit"` spacing, these are the k newest eligible runs.

- Runs skipped for spacing are listed in the output ("not used: created within 20 h of
  01JEXAMPLECAND000000000003"); they are never evaluated.
- **Fewer than k qualify:** the check is not evaluated, with the count and the reason ("found
  1 of 2 candidate runs made within 50 h before as of and at least 20 h apart; the newest is
  01JEXAMPLECAND000000000003, created 48 h 48 min before as of").
- **A taken run that did not succeed**, or whose logical circuit, shots, register or seed
  breaks a rule of section b or "Shared seeds", makes the check not evaluated, naming the run
  and the stage and error it recorded or the property. Qivot never replaces it with an older
  run.
- **Candidate runs that differ from each other** (amendment d) in workload source hash,
  recorded Python or package versions, or compile settings apart from the transpiler seed,
  make the check not evaluated, naming what differs and the runs. Qivot never replaces one of
  them with an older run.
- **Reuse:** a run stays a candidate for as long as it is among the k taken, so with one new
  run a day it is used in up to k successive evaluations (section e).

**Calibration checks** use the device's snapshot with the newest live capture at or before
`as_of`. Capturing identical content adds a capture to the existing snapshot (ADR 0005), so
that time is when Qivot last read the device. If it is older than `snapshot_max_age_hours`,
the check is not evaluated; the JSON still names that snapshot and its age, as the reason
refers to them, but none of its values is used (recorded in M2a, 2026-12-26). Two snapshots with the same newest live capture time are ordered
by snapshot ID, the larger first.

**Calibration checks do not read measurement history (amendment f, 2026-12-26).** They reuse
the age and value logic of ADR 0011 (`footprint_ages` in `qivot/compare/ages.py`) without its
stored intervals, so `measurement_history` is never called. The snapshot is chosen from the
stored snapshot list and each listed snapshot's captures, which read no raw payload; only the
chosen snapshot is loaded.

**Scheduling.** Qivot sends no email and no message in M2. The scheduler runs two commands
and acts on the second one's exit code or JSON: first the command that makes new data
(`qivot run` for results, `qivot snapshot capture` for calibration), then `qivot check`.

**Run the check even when the first command did not work.** If the first command did not run
or stopped with an error, the check still runs and sees the previous data, and the age limits
the user wrote decide: too few recent candidate runs, or a snapshot older than its limit,
give "could not be evaluated" (Example 3). With `"no_limit"`, old runs or an old snapshot are
evaluated again and give the same outcome as before; the output shows their times. Chaining
with `&&` would skip the check whenever the first command stops, and then nothing at all is
reported; the age limits make the gap visible instead.

**cron, daily** (a script the user writes, called from `crontab`; cron's `PATH` is short, so
the full path to `qivot` is given):

```sh
#!/bin/sh
cd "$HOME/ghz-project" || exit 1
"$HOME/.venvs/qivot/bin/qivot" run workloads/ghz_star.py --backend fake_example --seed-transpiler 7
"$HOME/.venvs/qivot/bin/qivot" snapshot capture --backend ibm_example --account my-account
"$HOME/.venvs/qivot/bin/qivot" check checks/ghz.toml --json > "logs/check-$(date +%F).json"
code=$?
case $code in
  0) ;;
  3) echo "a condition in checks/ghz.toml is met" | mail -s "qivot check" me@example.org ;;
  4) echo "a check could not be evaluated" | mail -s "qivot check" me@example.org ;;
  *) echo "qivot check exited $code" | mail -s "qivot check" me@example.org ;;
esac
```

The mail lines are the user's choice of notifier, outside Qivot.

**CI, results on a simulator.** The job runs the workload, then the check:

```sh
qivot run workloads/ghz_star.py --backend fake_example --seed-transpiler 7 --tag ci=1
qivot check checks/ghz.toml
```

The run is left without `--seed` or `--seed-simulator`, so its simulator seed is fresh: a
fixed `--seed 7` would give the same counts on every unchanged commit and could share a seed
with a group run (not evaluated). With k ≥ 2 and a spacing in hours, a check in CI uses the
runs of earlier jobs as the other candidates. Since the k candidates must have the same
workload source, versions and compile settings (amendment d), a commit that changes any of
them gives "could not be evaluated" until k runs of the new state exist. A user who wants
each CI job judged on its own runs makes k runs in the job and writes `"no_limit"` spacing,
knowing that runs made minutes apart share conditions (section "Candidate runs made close
together"). The job's exit
code is the check's: 3 or 4 make the job stop, by the CI system's own rules. The CI machine
needs the store that holds the group (`QIVOT_HOME`); a group run missing from it makes the
check not evaluated, naming the run.

## Examples

All IDs, devices, counts, values and times below are made up. The device `ibm_example` and
the fake `fake_example` (mapped to it for these examples) do not exist; none of the numbers
is IBM calibration data or a suggestion.

The baseline group is 19 runs of `ghz_star` on `fake_example`, 1000 shots each, made between
2027-01-02 and 2027-01-10 with transpiler seed 7 and distinct simulator seeds. Their GHZ
counts (of 1000) are 878, 886, 891, 893, 895, 897, 899, 901, 903, 904, 905, 907, 909, 910,
912, 914, 917, 920 and 925: mean 0.9035, median 0.904, minimum 0.878, maximum 0.925,
standard deviation of per-run values 0.0119, binomial standard deviation at the mean for
1000 shots 0.0093. Candidate runs were made daily with unseeded simulators:
`01JEXAMPLECAND000000000001` at 2027-01-11T06:08:00Z (869 of 1000),
`01JEXAMPLECAND000000000002` at 2027-01-12T06:10:00Z (872) and
`01JEXAMPLECAND000000000003` at 2027-01-13T06:12:00Z (881). The device was captured on
2027-01-10 at 06:55 and 2027-01-13 at 06:55, not on 2027-01-11 and 2027-01-12.

All three examples use the same file, `checks/ghz.toml`, shown in full each time.

### Example 1: condition met (exit 3, with two checks that could not be evaluated)

File `checks/ghz.toml`:

```toml
# checks/ghz.toml: conditions for the GHZ-star workload. Kept in version control.
schema = "qivot.checks.1"

[[check]]
name = "ghz-probability"
kind = "observable"
observable = { name = "ghz", bitstrings = ["00000", "11111"] }
baseline_runs = [
  "01JEXAMPLEBASE000000000001", "01JEXAMPLEBASE000000000002",
  "01JEXAMPLEBASE000000000003", "01JEXAMPLEBASE000000000004",
  "01JEXAMPLEBASE000000000005", "01JEXAMPLEBASE000000000006",
  "01JEXAMPLEBASE000000000007", "01JEXAMPLEBASE000000000008",
  "01JEXAMPLEBASE000000000009", "01JEXAMPLEBASE000000000010",
  "01JEXAMPLEBASE000000000011", "01JEXAMPLEBASE000000000012",
  "01JEXAMPLEBASE000000000013", "01JEXAMPLEBASE000000000014",
  "01JEXAMPLEBASE000000000015", "01JEXAMPLEBASE000000000016",
  "01JEXAMPLEBASE000000000017", "01JEXAMPLEBASE000000000018",
  "01JEXAMPLEBASE000000000019",
]
candidate = "newest"                 # the newest runs of the group's workload and backend
candidate_runs = 2                   # k: every one must lie beyond the whole group
candidate_min_spacing_hours = 20     # or "no_limit"; only for candidate_runs of 2 or more
candidate_max_age_hours = 50         # every candidate made within this time before as of
direction = "below"                  # "below", "above" or "either"
shift = 0.02                         # candidate minus group mean, in probability
false_alarm_rate = 0.005             # largest accepted; the rule's rate here is 1/210

[[check]]
name = "cz-error"
kind = "calibration_value"
device = "ibm_example"
footprint_run = "01JEXAMPLEFOOT000000000001"
operation = "cz"                     # omit for a qubit parameter such as T1
parameter = "gate_error"
unit = ""                            # as the provider reports it; compared, never converted
when = "any_above"                   # "any_above" or "any_below"
limit = 0.01
snapshot_max_age_hours = 26

[[check]]
name = "t1-age"
kind = "calibration_age"
device = "ibm_example"
footprint_run = "01JEXAMPLEFOOT000000000001"
parameter = "T1"
older_than_hours = 48
snapshot_max_age_hours = 26
```

Command:

```sh
qivot check checks/ghz.toml --as-of 2027-01-12T07:00:00Z
```

Output:

```text
1 met: ghz-probability
0 not met
2 could not be evaluated: cz-error, t1-age
Checks in checks/ghz.toml (qivot.checks.1, file sha256:5d1c…e2a0)
As of 2027-01-12T07:00:00Z (given)

ghz-probability: condition met
  Condition: each of 2 candidate runs below every baseline run and more than 0.02 below
    the group's mean; candidates at least 20 h apart, made within 50 h before as of
  Observable ghz: 00000, 11111 in register meas; 1000 shots per run
  Baseline group: 19 runs (group sha256:8b07…41f3), ghz_star on fake_example,
    created 2027-01-02T06:10:00Z to 2027-01-10T06:14:00Z
    per-run values: mean 0.9035, median 0.9040, min 0.8780, max 0.9250
    spread: SD of per-run values 0.0119; binomial SD at the mean, 1000 shots, 0.0093
  Candidate runs:
    01JEXAMPLECAND000000000002  created 2027-01-12T06:10:00Z (50 min before as of)
      0.8720 (872 of 1000), minus group mean -0.0315
    01JEXAMPLECAND000000000001  created 2027-01-11T06:08:00Z (24 h 52 min before as of)
      0.8690 (869 of 1000), minus group mean -0.0345
  Below every baseline run: 2 of 2 candidate runs (lowest baseline run 0.8780)
  Chance with nothing changed, all 21 runs exchangeable: 1/C(21,2) = 1/210 = 0.0048
    (stated rate 0.005)
  Varies within the group: simulator seed (19 distinct)
  Candidate runs differ from the group in: workload source (sha256:77aa…),
    qiskit 2.6.3 -> 2.7.0

cz-error: could not be evaluated
  The newest live capture of ibm_example, of snapshot 01JEXAMPLESNAP000000000006, is from
  2027-01-10T06:55:00Z, 48 h 5 min before as of; the stated limit is 26 h.

t1-age: could not be evaluated
  The newest live capture of ibm_example, of snapshot 01JEXAMPLESNAP000000000006, is from
  2027-01-10T06:55:00Z, 48 h 5 min before as of; the stated limit is 26 h.

Chance with nothing changed, summed over observable checks: at most 0.0048 per evaluation
(stated rates: 0.005).
This outcome is not stored. Limitations: --verbose or --json.
```

Exit code: 3. The JSON's `summary.not_evaluated` is
`{"count": 2, "checks": ["cz-error", "t1-age"]}`.

The output lists what the candidate runs differ in, and does not say that either difference
produced the lower values.

### Example 2: conditions not met (exit 0)

One day later. The scheduled run and capture were made.

File `checks/ghz.toml`, unchanged (same SHA-256, `5d1c…e2a0`):

```toml
# checks/ghz.toml: conditions for the GHZ-star workload. Kept in version control.
schema = "qivot.checks.1"

[[check]]
name = "ghz-probability"
kind = "observable"
observable = { name = "ghz", bitstrings = ["00000", "11111"] }
baseline_runs = [
  "01JEXAMPLEBASE000000000001", "01JEXAMPLEBASE000000000002",
  "01JEXAMPLEBASE000000000003", "01JEXAMPLEBASE000000000004",
  "01JEXAMPLEBASE000000000005", "01JEXAMPLEBASE000000000006",
  "01JEXAMPLEBASE000000000007", "01JEXAMPLEBASE000000000008",
  "01JEXAMPLEBASE000000000009", "01JEXAMPLEBASE000000000010",
  "01JEXAMPLEBASE000000000011", "01JEXAMPLEBASE000000000012",
  "01JEXAMPLEBASE000000000013", "01JEXAMPLEBASE000000000014",
  "01JEXAMPLEBASE000000000015", "01JEXAMPLEBASE000000000016",
  "01JEXAMPLEBASE000000000017", "01JEXAMPLEBASE000000000018",
  "01JEXAMPLEBASE000000000019",
]
candidate = "newest"                 # the newest runs of the group's workload and backend
candidate_runs = 2                   # k: every one must lie beyond the whole group
candidate_min_spacing_hours = 20     # or "no_limit"; only for candidate_runs of 2 or more
candidate_max_age_hours = 50         # every candidate made within this time before as of
direction = "below"                  # "below", "above" or "either"
shift = 0.02                         # candidate minus group mean, in probability
false_alarm_rate = 0.005             # largest accepted; the rule's rate here is 1/210

[[check]]
name = "cz-error"
kind = "calibration_value"
device = "ibm_example"
footprint_run = "01JEXAMPLEFOOT000000000001"
operation = "cz"                     # omit for a qubit parameter such as T1
parameter = "gate_error"
unit = ""                            # as the provider reports it; compared, never converted
when = "any_above"                   # "any_above" or "any_below"
limit = 0.01
snapshot_max_age_hours = 26

[[check]]
name = "t1-age"
kind = "calibration_age"
device = "ibm_example"
footprint_run = "01JEXAMPLEFOOT000000000001"
parameter = "T1"
older_than_hours = 48
snapshot_max_age_hours = 26
```

Command:

```sh
qivot check checks/ghz.toml --as-of 2027-01-13T07:00:00Z
```

Output:

```text
0 met
3 not met: ghz-probability, cz-error, t1-age
0 could not be evaluated
Checks in checks/ghz.toml (qivot.checks.1, file sha256:5d1c…e2a0)
As of 2027-01-13T07:00:00Z (given)

ghz-probability: condition not met
  Condition: each of 2 candidate runs below every baseline run and more than 0.02 below
    the group's mean; candidates at least 20 h apart, made within 50 h before as of
  Observable ghz: 00000, 11111 in register meas; 1000 shots per run
  Baseline group: 19 runs (group sha256:8b07…41f3), ghz_star on fake_example,
    created 2027-01-02T06:10:00Z to 2027-01-10T06:14:00Z
    per-run values: mean 0.9035, median 0.9040, min 0.8780, max 0.9250
    spread: SD of per-run values 0.0119; binomial SD at the mean, 1000 shots, 0.0093
  Candidate runs:
    01JEXAMPLECAND000000000003  created 2027-01-13T06:12:00Z (48 min before as of)
      0.8810 (881 of 1000), minus group mean -0.0225; 1 baseline run at or below it
    01JEXAMPLECAND000000000002  created 2027-01-12T06:10:00Z (24 h 50 min before as of)
      0.8720 (872 of 1000), minus group mean -0.0315
  Below every baseline run: 1 of 2 candidate runs (lowest baseline run 0.8780)
  Chance with nothing changed, all 21 runs exchangeable: 1/C(21,2) = 1/210 = 0.0048
    (stated rate 0.005)
  Varies within the group: simulator seed (19 distinct)
  Candidate runs differ from the group in: workload source (sha256:77aa…),
    qiskit 2.6.3 -> 2.7.0

cz-error: condition not met
  Condition: any cz gate_error of the footprint above 0.01
  Footprint: run 01JEXAMPLEFOOT000000000001 (fake_example, mapped to ibm_example),
    qubits 0 1 2 3 4, cz on (0,1) (1,2) (1,3) (1,4)
  Snapshot 01JEXAMPLESNAP000000000007, ibm_example, last live capture 2027-01-13T06:55:00Z
    (5 min before as of; stated limit 26 h)
  cz gate_error: (0,1) 0.0031  (1,2) 0.0042  (1,3) 0.0057  (1,4) 0.0068
    largest 0.0068 on (1,4); 4 of 4 resources have a value

t1-age: condition not met
  Condition: any T1 of the footprint older than 48 h as of 2027-01-13T07:00:00Z
  Snapshot 01JEXAMPLESNAP000000000007 (as above)
  T1 age as of: oldest 25 h 10 min, on qubit 3 (dated 2027-01-12T05:50:00Z);
    5 of 5 qubits have an age

Chance with nothing changed, summed over observable checks: at most 0.0048 per evaluation
(stated rates: 0.005).
This outcome is not stored. Limitations: --verbose or --json.
```

Exit code: 0.

The newest candidate run is 0.0225 below the group's mean, beyond the stated shift, but one
of the group's own runs (0.878) is lower still, so not every candidate lies beyond the whole
group. Run `01JEXAMPLECAND000000000002`, the run that was low in Example 1, is a candidate
again here: it is used in two successive evaluations (section e).

### Example 3: could not be evaluated (exit 4)

Two days later, on 2027-01-15. The scheduled `qivot run` and `qivot snapshot capture` did
not run on 2027-01-14 and 2027-01-15 (the machine was off).

File `checks/ghz.toml`, unchanged (same SHA-256, `5d1c…e2a0`):

```toml
# checks/ghz.toml: conditions for the GHZ-star workload. Kept in version control.
schema = "qivot.checks.1"

[[check]]
name = "ghz-probability"
kind = "observable"
observable = { name = "ghz", bitstrings = ["00000", "11111"] }
baseline_runs = [
  "01JEXAMPLEBASE000000000001", "01JEXAMPLEBASE000000000002",
  "01JEXAMPLEBASE000000000003", "01JEXAMPLEBASE000000000004",
  "01JEXAMPLEBASE000000000005", "01JEXAMPLEBASE000000000006",
  "01JEXAMPLEBASE000000000007", "01JEXAMPLEBASE000000000008",
  "01JEXAMPLEBASE000000000009", "01JEXAMPLEBASE000000000010",
  "01JEXAMPLEBASE000000000011", "01JEXAMPLEBASE000000000012",
  "01JEXAMPLEBASE000000000013", "01JEXAMPLEBASE000000000014",
  "01JEXAMPLEBASE000000000015", "01JEXAMPLEBASE000000000016",
  "01JEXAMPLEBASE000000000017", "01JEXAMPLEBASE000000000018",
  "01JEXAMPLEBASE000000000019",
]
candidate = "newest"                 # the newest runs of the group's workload and backend
candidate_runs = 2                   # k: every one must lie beyond the whole group
candidate_min_spacing_hours = 20     # or "no_limit"; only for candidate_runs of 2 or more
candidate_max_age_hours = 50         # every candidate made within this time before as of
direction = "below"                  # "below", "above" or "either"
shift = 0.02                         # candidate minus group mean, in probability
false_alarm_rate = 0.005             # largest accepted; the rule's rate here is 1/210

[[check]]
name = "cz-error"
kind = "calibration_value"
device = "ibm_example"
footprint_run = "01JEXAMPLEFOOT000000000001"
operation = "cz"                     # omit for a qubit parameter such as T1
parameter = "gate_error"
unit = ""                            # as the provider reports it; compared, never converted
when = "any_above"                   # "any_above" or "any_below"
limit = 0.01
snapshot_max_age_hours = 26

[[check]]
name = "t1-age"
kind = "calibration_age"
device = "ibm_example"
footprint_run = "01JEXAMPLEFOOT000000000001"
parameter = "T1"
older_than_hours = 48
snapshot_max_age_hours = 26
```

Command:

```sh
qivot check checks/ghz.toml --as-of 2027-01-15T07:00:00Z
```

Output:

```text
0 met
0 not met
3 could not be evaluated: ghz-probability, cz-error, t1-age
Checks in checks/ghz.toml (qivot.checks.1, file sha256:5d1c…e2a0)
As of 2027-01-15T07:00:00Z (given)

ghz-probability: could not be evaluated
  Found 1 of 2 candidate runs made within 50 h before as of and at least 20 h apart:
  01JEXAMPLECAND000000000003, created 2027-01-13T06:12:00Z (48 h 48 min before as of).
  The next run of ghz_star on fake_example, 01JEXAMPLECAND000000000002, was created
  72 h 50 min before as of.

cz-error: could not be evaluated
  The newest live capture of ibm_example, of snapshot 01JEXAMPLESNAP000000000007, is from
  2027-01-13T06:55:00Z, 48 h 5 min before as of; the stated limit is 26 h.

t1-age: could not be evaluated
  The newest live capture of ibm_example, of snapshot 01JEXAMPLESNAP000000000007, is from
  2027-01-13T06:55:00Z, 48 h 5 min before as of; the stated limit is 26 h.

This outcome is not stored. Limitations: --verbose or --json.
```

Exit code: 4.

Had the file said `"no_limit"` for `candidate_max_age_hours` and `snapshot_max_age_hours`, the
check would have taken runs `…003` and `…002` and the snapshot of 2027-01-13 and repeated the
outcomes of Example 2, with their times shown.

## Validation plan

Offline simulation only: no network, no IBM call, no hardware. Not run in this step. The
scripts go under `experiments/check_validation/`, are committed before they generate data
(`CLAUDE.md` step workflow, item 6), and their directory is added to the experiments `MYPYPATH`
gate. The acceptance limits below are fixed now, before any data exists. A change to the
method after data is seen is a new method version with a new validation, never a re-analysis
of the same data. Results go to this ADR's Findings.

**Generating groups with real run-to-run variation (synthetic counts).** Each run i draws its
own underlying probability p_i, then its count ~ Binomial(m, p_i). Between-run variation is
set by τ, the standard deviation of p_i, in units of the per-run sampling spread
σ_s = √(p₀(1 − p₀)/m):

- `beta`: p_i from a Beta distribution with mean p₀ and standard deviation τ (τ = 0: every
  run has p₀);
- `heavy`: logit(p_i) = logit(p₀) + s·t₃, a Student t with 3 degrees of freedom, scaled so
  that the standard deviation of p_i is τ (heavier tails than normal);
- `shared` (candidates share device conditions): as `beta`, but the k candidates' deviations
  from p₀ share a common part, so that a fraction ρ of each candidate's total variance
  (between-run and sampling together) is shared between them; the group's runs are
  independent. This needs τ² ≥ ρ(τ² + σ_s²), so it is run with τ/σ_s = 2;
- `drift` (descriptive only, exchangeability broken on purpose): p_i rises or falls linearly
  over the group's runs, and the candidates continue the trend.

Grid: p₀ ∈ {0.5, 0.9, 0.99}; m ∈ {100, 1000}; τ/σ_s ∈ {0, 1, 2}; for direction `below`,
(n, k) ∈ {(9, 1), (19, 1), (99, 1), (13, 2), (19, 2)}, rule rates 0.1, 0.05, 0.01, 1/105 and
1/210; for direction `either`, (n, k) ∈ {(19, 1), (39, 1), (19, 2)}, rule rates 0.1, 0.05 and
2/210. That is 144 scenarios per model, 288 for `beta` and `heavy` together. Shift 0 in V1
and V2, the setting with the most false alarms. All seeds are fixed in the script
(`numpy.random.Generator(PCG64(seed))`).

**V1, false alarms when nothing changed (accept or reject).** For each `beta` and `heavy`
scenario: T trials, each with a new group and new candidates from the same process; T =
20,000 for rule rates of 0.05 or more and T = 100,000 below. Accepted if, in every scenario,
the observed rate is at most r + 4·√(r(1 − r)/T) for the rule's rate r: 0.1085 for 0.1,
0.0562 for 0.05, 0.0113 for 0.01, 0.0108 for 1/105 and 2/210, 0.0056 for 1/210. Four
standard errors, not two or three, since the grid has 288 scenarios and the method's true
rate is at most r in each: with three, one scenario in about 740 would exceed by chance,
about one chance in three over the grid; with four, about one in 31,000 per scenario, under
one in 100 over the grid. The tie-heavy scenarios (m = 100, p₀ = 0.99) are reported with
their rate beside r, to show how far below r ties push it. If any scenario exceeds its
limit, observable checks are not built (M2c does not start) until a new method version is
designed and validated.

**V1-control, pooled counts (accept or reject).** The `beta` scenarios with k = 1 and the
pooled method of section d (one-sided normal test of the candidate against the merged group
at r). Accepted if the pooled method's rate exceeds 0.0562 in every scenario with
τ/σ_s = 2, m = 1000 and r = 0.05 (the normal-model value is about 0.23). This shows that the
simulation contains between-run variation large enough to matter; if it does not, V1 says
nothing and the simulation is redesigned before V1 is read.

**V2, false alarms given a fixed group (descriptive).** 500 fixed groups at p₀ = 0.9,
m = 1000, τ/σ_s = 1, for (n, k) = (19, 1) and (13, 2), 2,000 sets of candidates each. Reports
the distribution of the per-group rate, for (19, 1) beside the Beta(1, 19) quantiles of
section e (median 0.036, 90th percentile 0.114). Its mean must meet the V1 limit; the spread
is reported, not judged.

**V3, detection of a change of stated size (accept or reject).** Every candidate's underlying
probability is lowered by Δ = 3σ, with σ = √(τ² + σ_s²), at p₀ = 0.9, m = 1000, direction
`below`, `beta` model, τ/σ_s ∈ {0, 1, 2}, 20,000 trials each, for (n, k) = (19, 1), (99, 1),
(13, 2) and (19, 2). In probability, 3σ is 0.028, 0.040 and 0.064 for the three values of
τ/σ_s. Accepted if detection is at least the normal-model value of section c minus 0.05 in
each scenario: 0.80, 0.63, 0.73 and 0.68. Also with shift 0.02 and Δ = 0.02 + 3σ, with the
same limits. Detection at Δ = 1σ, 2σ and 4σ is reported beside the table of section c,
descriptively. If V3 is not accepted, the ADR's claims about n and k are corrected before
M2c, and the user decides whether M2c goes ahead.

**V6, shared device conditions between candidates (accept or reject as a control, the rest
descriptive).** The `shared` model with ρ ∈ {0, 0.25, 0.5}, p₀ = 0.9, m = 1000,
τ/σ_s = 2, (n, k) = (13, 2) and (19, 2), 100,000 trials each. Reports the rate beside the
normal-model values of section "Candidate runs made close together" (0.0095, 0.016, 0.025;
0.0048, 0.0089, 0.015). Accepted as a working simulation if, for (13, 2) at ρ = 0.5, the rate
exceeds the V1 limit 0.0108: the simulation then shows the effect the spacing key is there
for. The size of the effect is reported, not judged, and supports limitation 3.

**V4, end to end through the store (accept or reject).** On a fake backend, offline:
`examples/ghz_star.py` on `fake_fez`, 1000 shots, through `RunService` into a fresh store
(`QIVOT_HOME` set to a gitignored directory). Between-run variation comes from compilation, as
in the M1.1v addendum: 200 runs with transpiler seeds 0 to 199 at optimization level 2 and
distinct simulator seeds. The script draws 2,000 trials, each a random 19 of the 200 as the
group and one or two others as the candidates (k = 1 and k = 2, spacing `"no_limit"`, since
the runs are made minutes apart; spacing in hours is covered by M2c's unit tests on stored
runs with set creation times), writes the check file, runs `qivot check --json` through the
CLI, and recomputes the outcome from the stored counts with a separate implementation in the
script. Accepted if the two agree on every trial (outcome, counts beyond the group, every
difference). The false-alarm count is reported descriptively (the trials share runs, so it
is not a calibrated test). Also: a group with two runs sharing a simulator seed, a candidate
sharing a seed with a group run, and two candidates sharing a seed, each must give "could not
be evaluated" with the seed named; and a group naming a run ID absent from the store must
give "could not be evaluated" with that ID named.

**V5, drift (descriptive).** The `drift` model, with a trend over the group of 1σ and 2σ:
the rate at which candidates continuing the trend meet the condition, for k = 1 and k = 2,
reported to support limitation 3, not judged.

**Runtime and size.** The synthetic part is vectorized numpy and should take minutes. V4
makes 200 runs, about 6 minutes at the M1.1v addendum's speed, and a store of about 110 MB.

## What M2 will not do

- Send email, messages or webhooks, run as a background process, or schedule itself.
- Run workloads, capture snapshots or make any network call inside `qivot check`.
- Choose devices, recommend a backend, a seed, a layout or a setting, or route workloads.
- Propose a value of n, k, the shift, the spacing or the rate.
- Say why a condition was met, attribute a difference, or label a result in any other way
  than met, not met or could not be evaluated.
- Ship default limits, suggest limits, or derive limits from data.
- **Check a rewritten circuit against a baseline group.** A candidate whose logical circuit
  differs from the group's is not checkable in M2, even if the observable means the same; this
  use is not covered. It is a backlog item (`PLAN.md`).
- Store check outcomes, or control false alarms with sequential methods.
- Check the result distribution (TVD), more than one classical register, or parity or
  expectation-value observables.
- Apply a multiple-comparison correction on its own.
- Convert units, or check calibration of one device against another.
- Change the run schema, the snapshot schema, comparison rules, `ComparisonPolicy`, existing
  command output, goldens or the store; add a dependency.
- Add a hub entry (a later step, if asked for).

## Build plan

Each step is reviewed and approved separately, with the gates and the neutral-wording check.

1. **M2a: `qivot check` with calibration conditions.** The file format (`qivot.checks.1`,
   `tomllib`, frozen models), the command, exit codes 0, 2, 3, 4 and 1, the three outcomes,
   the summary lines first and the JSON `summary`, text and JSON, `--as-of`, the snapshot rule
   (newest live capture, `snapshot_max_age_hours`), the footprint from a stored run with the
   fake mapping and a missing `footprint_run` named, `calibration_value` and
   `calibration_age` over the age logic of ADR 0011 (`footprint_ages`) without stored
   intervals (amendment f). Offline tests on the committed fixture;
   docs (`docs/architecture.md` exit-code table, README, `CLAUDE.md`, `CHANGELOG.md`); a
   manual check by the user on their own store. Useful on its own: a daily capture followed by
   a check tells the user when the qubits their circuit uses report a value or a date beyond
   their limit, or that no capture was made.
2. **M2b: the rank method for k candidate runs and its offline validation, no command.** A
   pure module in `src/qivot/compare/` (group identity rules, shared-seed rule over all
   n + k runs, rule A and its rate 1/C(n + k, k), differences), with unit tests, and the
   validation scripts V1, V1-control, V2, V3, V5 and V6, committed before they run; results
   in this ADR's Findings. M2c starts only if V1, V1-control and V6's control are accepted;
   if V3 is not, the user decides whether M2c goes ahead.
3. **M2c: observable checks in `qivot check`.** The `observable` kind in the file, the group
   and candidate rules (sections b, j), candidate selection with spacing and age, outputs,
   then V4 through the CLI; docs; a manual check by the user.

## Consequences

- **Good:** a condition is written once, in a reviewable file, and checked by a read-only
  command whose three outcomes a script can tell apart, with the counts of each in the first
  lines; missing and old data are visible, and a missing run is named.
- **Good:** the chance of meeting a condition with nothing changed is exact, 1/C(n + k, k),
  without any assumption about the shape of run-to-run variation, and the output shows the
  spread the group allowed for.
- **Good:** k candidate runs reach low rates with groups of a size a hardware user can keep
  (15 runs for about 0.01 with k = 2), and one odd run cannot meet a k ≥ 2 condition.
- **Good:** no stored state, no schema change, no dependency.
- **Cost:** with k = 1, groups are large for low rates (19 runs at 0.05, 99 at 0.01). With
  k ≥ 2, a change is seen only after k spaced runs, and a short-lived change is not seen.
- **Cost:** a fixed group makes false alarms cluster on unlucky groups, and candidate runs
  reused across evaluations make them come together (section e).
- **Cost:** a two-step schedule; the user's scheduler, not Qivot, does the notifying.
- **Known gap:** exchangeability is assumed, not checked: between the group and the
  candidates (a group that does not contain the variation the candidates meet) and among the
  candidates (shared conditions). The spacing key and the printed times reduce and show the
  second; nothing checks either.
- **Revisit when:** repeated hardware runs show how between-run variation is shaped (option 2
  may then be justified); a user asks for history-based control, distribution conditions,
  rule B for k ≥ 3 or rewritten circuits against a group; a second provider is added (the
  file names devices and parameters as the provider does).

## Weakest part

The rank method rests on exchangeability, and on hardware that is the assumption most likely
not to hold, now in two places. A device drifts, and a group made last week may not contain
this week's ordinary variation; and the k candidate runs, being recent, can share conditions
the group's runs do not (half the variance shared turns 1/105 into about 0.025). The method
cannot detect either; it prints the group's span, the candidates' times and the spacing.
Evidence that would change this design: repeated hardware runs showing stable, near-normal
between-run variation (option 2 could then run with smaller groups, labeled with that
assumption), measured correlation between runs a given time apart on a device (the spacing
key could then be checked against it), or users who will not keep the groups and candidate
runs rule A needs.

## Review of 2026-12-26

The user reviewed the first proposal on 2026-12-26. The ADR stayed Proposed until its
acceptance later the same day. Decisions made, applied in the sections above:

| Topic | Decision |
|---|---|
| k candidate runs | The rank method is extended: a statistical check can require k candidate runs, all beyond every value of the n group runs, after the user's shift. k is a required key with no default; the minimum spacing between candidate runs is a required key for k ≥ 2, with `"no_limit"` written out. The shared-seed guard applies across all n + k runs. |
| Q2, a rewritten circuit | Not checkable in M2. A backlog item covers comparing a rewritten circuit with a baseline group; "What M2 will not do" says this use is not covered. |
| Q3, method | The rank method, extended as above. The normal prediction bound stays a recorded alternative, with the evidence that would reopen it (section d). |
| Q8, exit codes | 3 and 4 accepted. With exit 3 and checks that could not be evaluated, the first lines of the text output and the JSON field `summary.not_evaluated` both say how many and which. |
| Missing run | A run named in the file and missing from the store gives "could not be evaluated", exit 4, with a message naming the missing ID. |
| Q9, `qivot test --baseline` | Dropped. |

## Acceptance of 2026-12-26

The user accepted this ADR on 2026-12-26, with the answers and amendments below, applied in
the sections above.

| Topic | Decision |
|---|---|
| Q1 | Accepted: calibration value and age first (M2a), then the observable (M2c); the distribution deferred. |
| Q4 | Accepted: no floor on n beyond what the rule's rate and the stated rate imply. Every observable check always prints its group's size and the time span its runs were created in. |
| Q5, Q6, Q7, Q11 | Accepted as recommended. |
| Q10 | Accepted, with amendment d. |
| Shift | Applies to each candidate run, not to the candidates' mean (rule A as written). |
| Reuse | No extra rule for runs reused between evaluations; section e states how outcomes then come together. |
| a | Nothing matched is never "not met" (section g, three-valued outcomes). |
| b | Numbers must be finite: `nan`, `inf`, `-inf` and booleans are refused in every numeric key, exit 2 (sections g and h). |
| c | The footprint is fixed: printed with its run in every evaluated calibration check, and limitation 8 (sections b and h). |
| d | The k candidate runs must match each other in workload source hash, recorded Python and package versions and compile settings apart from the transpiler seed (section b table, section j, CI paragraph). |
| e | A fixed group with k = 2: rates given the group, and no replacement of a group only since its check keeps being met (section e). |
| f | Calibration checks do not read measurement history, and the snapshot is chosen without loading every snapshot's raw payload (section j, build plan). |

## Open questions

All settled: Q2, Q3, Q8 and Q9 by the review of 2026-12-26, the rest on acceptance the same
day.

| # | Question | Recommendation |
|---|---|---|
| Q1 | Kinds in M2 | **Accepted 2026-12-26:** calibration value and calibration age (M2a), then the named observable (M2c); the distribution deferred. |
| Q2 | May the candidates' logical circuit differ from the group's? | **Settled 2026-12-26:** no, not in M2; a backlog item covers comparing a rewritten circuit with a baseline group. |
| Q3 | Method | **Settled 2026-12-26:** the rank method, extended to k candidate runs, all beyond every group run after the shift (rule A); the normal prediction bound stays a recorded alternative. |
| Q4 | Smallest group, and n and k | **Accepted 2026-12-26:** exactly what the rule's rate 1/C(n + k, k) and the user's stated rate imply (section c); no other floor on n or k; k required with no default. k = 2 or 3 allows groups of 3 to 5 runs at rates of 0.05 to 0.10, which span little, so the group's size and time span are always printed. |
| Q5 | Many checks | **Accepted 2026-12-26:** Per-check rates written by the user; the sum of the rules' rates and of the stated rates printed; no automatic correction. |
| Q6 | Storage | **Accepted 2026-12-26:** Not stored (option 1). |
| Q7 | File | **Accepted 2026-12-26:** TOML with `tomllib`; whole hours; `"no_limit"` written out; the key rules of section g for `candidate_runs`, `candidate_min_spacing_hours` and `candidate_max_age_hours`. |
| Q8 | Command and codes | **Settled 2026-12-26:** `qivot check`; 0, 3, 4, 2, 1 as in section h; the summary lines first and `summary` in JSON. |
| Q9 | `qivot test --baseline` | **Settled 2026-12-26:** dropped; `qivot check` replaces it. |
| Q10 | Candidates | **Accepted 2026-12-26, with amendment d** (the k candidates must match each other). `"newest"`: the newest eligible run, then the newest at least the spacing before the last one taken, until k; every candidate within the age limit; whatever their status, with no replacement of a run that breaks a rule. **Settled 2026-12-26 in part:** a missing run gives "could not be evaluated", exit 4, naming the ID. |
| Q11 | Build plan | **Accepted 2026-12-26:** M2a, M2b, M2c, each with its own approval. |
