# ADR 0013: Alerts: user-defined checks

- **Status:** Proposed
- **Date:** 2026-12-26 (proposed)
- **Milestone:** M2 (`PLAN.md`). This ADR is M2-design, documentation only, on branch
  `docs/m2-alerts-design`. It replaces the two M2 design inputs in `PLAN.md` (the
  meaningfulness policy and `qivot test --baseline`) once accepted.

## Plain-English summary

You write down, once, a condition you want to hear about, in a small text file that you keep
in version control next to your code. For example: "tell me when the GHZ probability of my
newest run is more than 0.02 below that of my 19 reference runs", or "tell me when any `cz`
gate my circuit uses reports an error above 0.01", or "tell me when the `T1` values of my
qubits are more than 48 hours old". Every number in the file is yours. Qivot ships no limits
and suggests none.

Then you run `qivot check <FILE>` as often as you like, by hand, from cron or in CI. It reads
only what is already in your Qivot store. It runs nothing, and it never connects to the
network. For each condition it answers one of three things, with the numbers behind the
answer:

- **condition met**,
- **condition not met**, or
- **could not be evaluated**, with the reason: a run is missing, the newest run is older than
  the age you allowed, the runs differ in a way that makes the arithmetic meaningless, or
  your group of reference runs is too small for the false-alarm rate you asked for.

"Could not be evaluated" is never treated as "not met". The exit code tells a script which of
the three happened, so the script decides what to do: Qivot itself sends no email and no
message.

A condition on results is always checked against a **group** of reference runs (the baseline
group), never against one run, since one run can be high or low by chance (Context, M1.1v
addendum). The candidate meets the condition only if it lies beyond the shift you wrote and
it is more extreme than nearly all of the group, as set by the false-alarm rate you wrote:
with 19 reference runs and a rate of 0.05, the candidate must lie below all 19 of them. A run
that differs from the group's average by more than your shift, but no more than the group's
own runs differ from one another, does not meet it.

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
   the group and between the group and the candidate.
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
  the same function pairwise.
- **Observable counts.** `bitstring_set_counts(counts, bitstrings)` in
  `src/qivot/compare/observables.py` returns (k, n) for one run, counting a bitstring never
  observed as 0. `ObservableSpec` (`src/qivot/domain/comparison.py`) holds a name, sorted
  unique bitstrings, an optional `classical_register` and `bit_order`. A check reuses both.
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
| Named observable | A bitstring set (as `qivot compare --observable`), a baseline group, a direction, a shift and a false-alarm rate | The group method (sections b to e) |
| Result distribution | A limit on a distance (TVD) between the candidate and the group | The group method and a distance with a group reference |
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
same rank method (the distance of each of the n + 1 runs to the pooled counts of the other n
is exchangeable under no change), but what "met" would mean for a user is unclear. Deferred
until a user asks for it.

### b. The baseline group: definition, how it stays fixed, and what its runs share

**Definition.** A group is an explicit list of full run IDs in the check file
(`baseline_runs`). Selectors and ID prefixes are refused in the file (exit 2), since
`resolve` reads the store as it is now, and `latest~3` or a prefix can name another run later.
The group's identity is `group_id`, `hash_json` of the sorted IDs, printed with every
outcome. The group changes only when the file changes, and a version-controlled file shows
who changed it and when.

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
the group and which the candidate differs in, so the reader sees what the group counted as
ordinary variation and what the candidate changed.

| Property | Within the group | Group and candidate |
|---|---|---|
| Status `succeeded`, with counts | required | required |
| Provider (bit order) | required, same | required, same |
| Backend name | required, same | required, same (rule 8: another device is not a change of this one) |
| Workload name (as recorded) | required, same | required, same (used to find the candidate) |
| Logical circuit (OpenQASM 3 text) | required, identical | required, identical (open question Q2) |
| One classical register, same name and bitstring width | required | required |
| Shots | required, equal | required, equal (section d) |
| Static circuit (footprint not dynamic) | required | required |
| Simulator seed | distinct (section "Shared seeds") | distinct from every group run |
| Created at or before `as_of` | required | required |
| Compilation (transpiled OpenQASM 3 hash, compile config, compiler version) | reported | reported |
| Workload source hash and git commit | reported | reported |
| Environment (package versions) | reported | reported |
| Backend calibration snapshot of the run | reported | reported |

The reported class holds what a user may want to vary on purpose: a new compiler setting, a
new package version or a code change are what a CI check is for, and a group spread over
several compilations, days or calibrations defines that spread as ordinary.

**Shots.** The method compares per-run values, which is valid only if every run's value has
the same sampling spread. Equal shots guarantee that for one underlying distribution; unequal
shots would make the candidate more or less spread than the group whatever happened to the
device.

**Calibration conditions need no group.** They compare one reported value or age with a
limit, not a result with earlier results. Their footprint comes from one stored run, named
by full ID (`footprint_run`), and their snapshot is the snapshot of the named device with the
newest live capture at or before `as_of` (section j). A footprint run on a fake backend is
accepted only for its mapped device, with the presence check (ADR 0011, amendment b).
Snapshots reached only by historical lookup are never used: their capture time is a request
time (ADR 0011, section 1).

### c. The smallest group, and what a group of that size supports

The rank method (section d) gives a candidate below every one of n baseline runs the rank p
1/(n + 1), and nothing smaller. A condition with false-alarm rate α can therefore be met only
if 1/(n + 1) ≤ α, that is n ≥ 1/α − 1. For a condition in either direction, each side is
tested at α/2, so n ≥ 2/α − 1.

| Stated rate α | Smallest group, one direction | Smallest group, either direction |
|---|---|---|
| 0.10 | 9 | 19 |
| 0.05 | 19 | 39 |
| 0.02 | 49 | 99 |
| 0.01 | 99 | 199 |

**Rule.** A group smaller than its rate allows is not evaluated: "the group has 12 runs; at
the stated rate 0.05 a condition below can be met only with 19 or more". The minimum follows
from the user's own rate; Qivot sets no other floor.

**What such a group supports.** Detection probability of a candidate whose underlying value
moved by Δ, in units of the total spread σ (the standard deviation of a single run's value,
sampling and between-run variation together), with shift 0, computed by numerical
integration under a normal model (an illustration, not the validation, which tests it in
section "Validation plan"):

| Group, rate | Δ = 1σ | 2σ | 3σ | 4σ |
|---|---|---|---|---|
| 9 runs, 0.10 | 0.34 | 0.67 | 0.90 | 0.98 |
| 19 runs, 0.05 | 0.23 | 0.56 | 0.85 | 0.97 |
| 39 runs, 0.05 (at most 1 group run at or below) | 0.24 | 0.60 | 0.88 | 0.98 |
| 99 runs, 0.01 | 0.08 | 0.32 | 0.68 | 0.91 |

At 1000 shots and a value near 0.9, sampling alone gives σ ≈ 0.0095; with between-run
spread of the same size, σ ≈ 0.013, so 3σ ≈ 0.040. A group of 19 at rate 0.05 then detects a
drop of 0.040 about 85% of the time, and a drop of 0.013 about 23% of the time.

A group also supports nothing about variation it does not contain. Nineteen runs made in one
afternoon say nothing about day-to-day drift: the output prints the group's first and last
creation times, so the reader sees what it spans.

### d. The statistical method

The method must allow for variation between runs, not only sampling within a run.

| Option | Allows for between-run variation | Assumes | Smallest group at α = 0.05, one direction |
|---|---|---|---|
| 1. Pool the group's counts, test the candidate against them (Newcombe interval or the TVD sampling floor) | No | Every run sampled one distribution | 1 |
| 2. Per-run values, normal prediction bound (t with n − 1 degrees of freedom, from the group's mean and standard deviation) | Yes, through the spread of per-run values | Normal tails for between-run variation | about 3, with very wide bounds |
| 3. Per-run values, rank of the candidate among the group | Yes, through the per-run values themselves | Exchangeability: under no change, the candidate is one more draw like the group's runs | 19 |
| 4. Random-effects model (beta-binomial, estimate the between-run variance) | Yes, through a fitted variance | A model shape, and a variance estimated from few runs | about 5 |
| 5. Bootstrap the group's runs | Yes | Enough runs for tails at α | about 20, with Monte Carlo error |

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

**Recommendation: option 3, the rank of the candidate, plus the user's shift.**

- Per run i of the group: `k_i, m = bitstring_set_counts(...)` and the value `x_i = k_i/m`
  (`calculated`). The candidate gives `k_c` and `x_c`.
- For direction `below`: the rank p is `(1 + #{i : k_i ≤ k_c}) / (n + 1)` (`statistical`).
  For `above`: `(1 + #{i : k_i ≥ k_c}) / (n + 1)`. Equal shots let the comparison use the
  integers k, so a tie is decided the same way on every machine. A tie counts against
  meeting the condition, which keeps the rate an upper bound when counts repeat.
- The difference `d = x_c − mean(x_1 … x_n)` (`calculated`), candidate minus group, as every
  Qivot delta.
- **Met** for `below` when `d < −shift` and the rank p ≤ α. For `above`, `d > shift` and the
  rank p ≤ α. For `either`, when the `below` or the `above` condition is met, each at α/2.
  The shift is compared exactly: the value read from the file is converted to a decimal
  through `str()` and compared with `fractions.Fraction` arithmetic on the integers, so a
  difference exactly at the shift is decided the same way, not met, on every machine.
- **Not met** otherwise, once every rule of sections b and "Shared seeds" holds.

Why it bounds false alarms: if nothing changed, the candidate and the n group runs are n + 1
exchangeable draws, so the candidate's rank is uniform over 1 … n + 1 (ties only lower the
chance), and P(rank p ≤ α) ≤ α. The shift can only lower it further. Nothing in this argument
assumes a distribution shape, a sampling model or a value for τ.

**Context printed beside it, never used for the outcome:** the group's mean, median, minimum
and maximum; the standard deviation of the per-run values; and the binomial standard
deviation at the group mean for m shots (both `calculated`). Their ratio shows how much of the
group's spread is sampling alone, without Qivot calling it anything.

**Why not option 2.** It allows smaller groups (10 runs could give a rate of 0.01), but the
rate it claims holds only if between-run variation has normal tails, which Qivot has never
measured on hardware; a drifting device can have heavier ones. Option 3 needs larger groups
and in exchange claims nothing it cannot keep. If hardware data later show near-normal,
steady between-run variation, option 2 can be added as a second method, labeled with its
assumption ("Weakest part" below).

### Shared seeds (requirement 6)

The check applies `shared_simulator_seed` (`src/qivot/compare/distribution.py`) to every pair:

- **Within the group.** If any two group runs share a simulator seed on simulator backends,
  the check is not evaluated, naming each shared seed and its runs. Two such runs are not two
  draws: with the same transpiled circuit they give identical counts (M1.1v P4), and with
  nearly identical circuits strongly correlated ones (M1.1v, finding 1). The group would look
  narrower than independent runs, and a candidate would rank at the edge far more often than
  α.
- **Between the group and the candidate.** If the candidate shares a simulator seed with any
  group run, the check is not evaluated, naming the seed and the run: the candidate would be
  correlated with that run (the M1.1v between-group diagonal).
- **Unseeded runs** (seed `None`) draw fresh randomness, so they never count as sharing, as in
  the existing guard. Transpiler seeds may be shared: they fix a compilation, not a sample.
- **No switch.** `ComparisonPolicy.sampling_floor_requires_distinct_simulator_seeds` can turn
  the guard off for comparisons; checks have their own policy (`qivot.check.v1`) in which the
  rule is fixed.
- **Hardware runs** have no simulator seed, so the guard does not apply. Their independence is
  assumed and cannot be checked by Qivot; runs in one session can share drift. The output
  says so in its limitations and prints the group's time span.

### e. False alarms over repeated checks and over many checks

A false alarm here is "condition met" for an observable check when nothing changed.

- **One check, one evaluation:** at most α (section d).
- **Many checks in one file:** the chance that any of them is met with nothing changed is at
  most the sum of their rates (the union bound). The output prints this sum for every
  evaluation of the file. Qivot applies no automatic correction: a Bonferroni split would
  change rates the user wrote and raise every group's minimum size behind the user's back.
  A user who wants a file-wide rate of 0.05 over 5 checks writes 0.01 in each.
- **Repeated evaluations:** over D evaluations, each with a new candidate run, the expected
  number of false alarms is at most D times the sum. Worked example:

  | File | Per evaluation | Daily for 365 days |
  |---|---|---|
  | 1 observable check at 0.05 (group of 19) | at most 0.05 | about 18 |
  | 3 observable checks at 0.05 each (groups of 19) | at most 0.15 (0.143 if independent) | about 55 |
  | 3 observable checks at 0.01 each (groups of 99) | at most 0.03 | about 11 |

- **A fixed group makes false alarms cluster.** Every day's candidate is ranked against the
  same group, so the days are not independent. For a group of 19 at rate 0.05 (the candidate
  must lie below all 19), the false-alarm rate given the group is the chance that a new run
  falls below that group's lowest run, which varies from group to group as a Beta(1, 19)
  distribution: half of all groups give at most 0.036 per day (about 13 days a year), and one
  group in ten gives at least 0.114 (about 42 days a year). The expected count stays 18; an
  unlucky group shows many more. Larger groups narrow this: for 99 runs at 0.01, one group in
  ten gives at least 0.023.
- **The same candidate twice is not a new false alarm.** If no new run was made, a daily check
  ranks the same candidate again and repeats its outcome. The output names the candidate and
  its creation time, and `candidate_max_age_hours` (section j) turns an old candidate into
  "could not be evaluated".
- **Calibration conditions** have no sampling rate: "met" means the provider reported a value
  or a date beyond the limit. A reported value can cross a limit between re-measurements while
  the device does not change in the same way (M1.5d found a median `T1` coefficient of
  variation of 0.19 to 0.27 across re-measurements, D27). The output says so; Qivot cannot
  separate the two.
- **Not in M2:** sequential methods (CUSUM, "met on k of the last m days"), which need a
  history of outcomes (section f).

### f. Is a check's outcome stored?

Rule 8 says comparisons are never persisted. A check outcome is a comparison (a candidate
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
file, and with `--as-of` the candidate (the newest matching run created at or before that
time) and the snapshot (the newest live capture at or before it) are fixed, so the same file
and `--as-of` give the same outcome, byte for byte in JSON, unless the file changed (its
SHA-256 is printed). A later version that wants sequential control first tries recomputing
outcomes over past as-of times; if it still needs stored outcomes, its own ADR amends rule 8
for check outcomes explicitly, with an insert-only table.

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
Ages are whole hours (`*_hours`); where the user wants no age limit, the value is the string
`"no_limit"`, written out, never implied by a missing key.

Complete example (all IDs, names and numbers made up; none is a suggestion):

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
candidate = "newest"            # the newest run of the group's workload and backend
candidate_max_age_hours = 36
direction = "below"             # "below", "above" or "either"
shift = 0.02                    # candidate minus group mean, in probability
false_alarm_rate = 0.05

[[check]]
name = "cz-error"
kind = "calibration_value"
device = "ibm_example"
footprint_run = "01JEXAMPLEFOOT000000000001"
operation = "cz"                # omit for a qubit parameter such as T1
parameter = "gate_error"
unit = ""                       # as the provider reports it; compared, never converted
when = "any_above"              # "any_above" or "any_below"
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
follows from the known values, and is never decided by an unknown one:

- `calibration_value`, `any_above`: **met** if any known value is above the limit; **not met**
  if every footprint resource has a value in the stated unit and none is above; otherwise
  **not evaluated**, listing each resource without a usable value. `any_below` likewise.
- `calibration_age`: **met** if any known `age_at_as_of` of the parameter is above the limit;
  **not met** if every footprint resource has an age and none is above; otherwise **not
  evaluated**, listing each resource without an age and its reason (ADR 0011, section 5).
- A parameter that the ages report excludes (`NON_MEASUREMENT_PARAMETERS`) is not evaluated,
  with the exclusion and its source.

### h. Command name and exit codes

**Command:** `qivot check FILE [--as-of TIME] [--json] [--verbose]`. Read-only: both stores
are opened with SQLite `mode=ro`, nothing is written, no workload is loaded and no network
call is made. `--as-of` works as in `qivot snapshot ages` (explicit UTC offset; default now,
to the second, always printed with `as_of_source`).

Names considered: `check` (recommended: says what it does), `alert` (promises a notification
that Qivot does not send), `watch` (suggests a process that keeps running), `test` (section i).

**Exit codes.**

| Code | Meaning |
|---|---|
| 0 | Every check in the file was evaluated, and no condition is met. |
| 3 | At least one condition is met, whatever the other checks gave. |
| 4 | No condition is met, and at least one check could not be evaluated. |
| 2 | Usage error: the file cannot be read or parsed, a key is unknown, missing or of the wrong type, a value is out of range (a rate outside (0, 1), a bitstring with other characters than 0 and 1, a selector or prefix where a full run ID is required), two checks share a name, or `--as-of` has no offset. Checked before the store is opened. |
| 1 | The store is damaged or has another schema version, or any other error reaches `main()`. Nothing is evaluated. |

0, 1 and 2 keep the meaning they have for every Qivot command; 3 and 4 are new and used by no
other command. One deliberate difference: a run ID in the file that is not in the store makes
that check "could not be evaluated" (4), not exit 1 as in `qivot show`, since missing data is
an outcome (requirement 3) and the other checks of the file are still evaluated. When a file
holds both a met check and one that could not be evaluated, the exit code is 3; the JSON
gives every check's outcome, and the text summary counts all three. A script that needs both
facts reads the JSON.

Alternatives: met as exit 1 (as `grep` and `diff`), rejected since 1 already means an error
in Qivot; met as exit 0 ("something found"), rejected since a CI job then stays green exactly
when the user asked to be told.

**Output wording.** Each check prints "condition met", "condition not met" or "could not be
evaluated" (JSON `outcome`: `met`, `not_met`, `not_evaluated`), the condition in the user's
terms, and the numbers behind the outcome, each a `Metric` with its evidence kind, method and
method version. Rendered and JSON output contain none of the rule 8 words, nor `significan`,
`verdict`, `caus`, `degrad`, `stale`, `outdated`, `fresh`, `expired`, `trust`, `alarm` or
`healthy`, checked by a test. ("False alarm" is the design's word, in docs only; the output
says "the stated rate".) The output never says what produced a difference.

**Limitations, emitted with every evaluation** (in JSON, and in text with `--verbose`):

1. "A check reports whether the condition written in the file was met by stored records. It
   does not say why a value differs, and it does not judge a result."
2. "For an observable check, 'met' means that the candidate lies beyond the stated shift from
   the baseline group's mean and ranks at or beyond the stated rate among the group's runs. A
   candidate within the group's own spread does not meet it."
3. "The rank allows only for the variation the baseline group contains. Variation from times
   or conditions none of its runs met is not allowed for."
4. "Runs on hardware are assumed to be independent; Qivot cannot check this. Simulator runs
   that share a simulator seed are not evaluated."
5. "Calibration values and dates are the provider's, compared with the limit as given, with
   no unit conversion. A reported value can cross a limit between re-measurements while the
   device does not change in the same way."
6. "The stated rate bounds, per evaluation, how often an observable condition is met when
   nothing changed. Over many evaluations and many checks such outcomes add up; the sum of
   the rates in this file is printed."
7. "This outcome is not stored."

**Identity.** `check_report_id` = `hash_json` of the file's SHA-256, `as_of`, the policy
version `qivot.check.v1` and, per check, its group ID, candidate run ID or snapshot ID.
Method identifiers: `qivot.check.observable_rank` version 1, `qivot.check.calibration_value`
version 1, `qivot.check.calibration_age` version 1. With `--as-of`, `--json` is
byte-identical across invocations. `ComparisonPolicy.version`, `ENGINE_VERSION`, every
golden file and the run and snapshot schemas are unchanged.

### i. What becomes of `qivot test --baseline`

**Recommendation: drop it; `qivot check` replaces it.** The name `test` suggests a result
that is accepted or rejected, the reading rule 8 rules out. A single `--baseline` run is what
requirement 2 and the M1.1v addendum exclude. Its use, "tell me in CI when my change moved
the result", is an observable check whose candidate is the run CI just made. Keeping both
would give two commands for one question. On acceptance, `PLAN.md` removes it from the M2
inputs (`docs/product.md` no longer lists it since the vision update of 2026-12-26).

### j. Scheduling with cron or CI

Qivot sends no email and no message in M2. The scheduler runs two commands and acts on the
second one's exit code or JSON: first the command that makes new data (`qivot run` for
results, `qivot snapshot capture` for calibration), then `qivot check`.

**Run the check even when the first command did not work.** If the first command did not run
or stopped with an error, the check still runs and sees the previous data. The age limits the
user wrote then decide:

- `candidate = "newest"` takes the newest stored run, created at or before `as_of`, with the
  group's workload name and backend name, whatever its status. If it is older than
  `candidate_max_age_hours`, the check is not evaluated ("the newest run of ghz_star on
  fake_example was created 48 h 48 min before as of; the stated limit is 36 h"). If it did
  not succeed, the check is not evaluated, naming the run, the stage and the error it
  recorded; Qivot never moves on to an older run silently. If its logical circuit differs from
  the group's, the check is not evaluated with that reason.
- A calibration check uses the device's snapshot with the newest live capture at or before
  `as_of`. Capturing identical content adds a capture to the existing snapshot (ADR 0005), so
  that time is when Qivot last read the device. If it is older than
  `snapshot_max_age_hours`, the check is not evaluated.
- With `"no_limit"`, an old candidate or snapshot is evaluated again and gives the same
  outcome as before; the output shows its time.

Chaining with `&&` would skip the check whenever the first command stops, and then nothing at
all is reported; the age limits make the gap visible instead.

**cron, daily calibration** (a script the user writes, called from `crontab`; cron's `PATH`
is short, so the full path to `qivot` is given):

```sh
#!/bin/sh
cd "$HOME/ghz-project" || exit 1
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
with a group run (not evaluated). The job's exit code is the check's: 3 or 4 make the job
stop, by the CI system's own rules. The CI machine needs the store that holds the group
(`QIVOT_HOME`); a group run missing from it makes the check not evaluated.

## Examples

All IDs, devices, counts, values and times below are made up. The device `ibm_example` and
the fake `fake_example` (mapped to it for these examples) do not exist; none of the numbers
is IBM calibration data or a suggestion.

The baseline group in Examples 1 to 3 is 19 runs of `ghz_star` on `fake_example`, 1000 shots
each, made between 2027-01-02 and 2027-01-10 with transpiler seed 7 and distinct simulator
seeds. Their GHZ counts k (of 1000) are 878, 886, 891, 893, 895, 897, 899, 901, 903, 904,
905, 907, 909, 910, 912, 914, 917, 920 and 925: mean 0.9035, median 0.904, minimum 0.878,
maximum 0.925, standard deviation of per-run values 0.0119, binomial standard deviation at
the mean for 1000 shots 0.0093.

### Example 1: condition met

File `checks/ghz.toml`:

```toml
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
candidate = "newest"
candidate_max_age_hours = 36
direction = "below"
shift = 0.02
false_alarm_rate = 0.05
```

Command:

```sh
qivot check checks/ghz.toml --as-of 2027-01-12T07:00:00Z
```

Output:

```text
Checks in checks/ghz.toml (qivot.checks.1, file sha256:5d1c…e2a0)
As of 2027-01-12T07:00:00Z (given)

ghz-probability: condition met
  Condition: ghz below the baseline group's mean by more than 0.02, with rank p at most 0.05
  Observable ghz: 00000, 11111 in register meas; 1000 shots per run
  Baseline group: 19 runs (group sha256:8b07…41f3), ghz_star on fake_example,
    created 2027-01-02T06:10:00Z to 2027-01-10T06:14:00Z
    per-run values: mean 0.9035, median 0.9040, min 0.8780, max 0.9250
    spread: SD of per-run values 0.0119; binomial SD at the mean, 1000 shots, 0.0093
  Candidate: 01JEXAMPLECAND000000000001, created 2027-01-12T06:10:00Z (50 min before as of)
    value 0.8720 (872 of 1000)
  Candidate minus group mean: -0.0315 (stated: more than 0.02 below)
  Rank: 0 of 19 group runs at or below the candidate; rank p 1/20 = 0.050 (stated rate 0.05)
  Varies within the group: simulator seed (19 distinct)
  Candidate differs from the group in: workload source (sha256:77aa…), qiskit 2.6.3 -> 2.7.0

1 met, 0 not met, 0 could not be evaluated.
Sum of the stated rates in this file: 0.05 per evaluation.
This outcome is not stored. Limitations: --verbose or --json.
```

Exit code: 3.

The output lists what the candidate differs in, and does not say that either difference
produced the lower value.

### Example 2: conditions not met

File `checks/ghz-daily.toml`: the observable check of Example 1 and two calibration checks.

```toml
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
candidate = "newest"
candidate_max_age_hours = 36
direction = "below"
shift = 0.02
false_alarm_rate = 0.05

[[check]]
name = "cz-error"
kind = "calibration_value"
device = "ibm_example"
footprint_run = "01JEXAMPLEFOOT000000000001"
operation = "cz"
parameter = "gate_error"
unit = ""
when = "any_above"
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
qivot check checks/ghz-daily.toml --as-of 2027-01-13T07:00:00Z
```

Output:

```text
Checks in checks/ghz-daily.toml (qivot.checks.1, file sha256:c40e…19b7)
As of 2027-01-13T07:00:00Z (given)

ghz-probability: condition not met
  Condition: ghz below the baseline group's mean by more than 0.02, with rank p at most 0.05
  Observable ghz: 00000, 11111 in register meas; 1000 shots per run
  Baseline group: 19 runs (group sha256:8b07…41f3), ghz_star on fake_example,
    created 2027-01-02T06:10:00Z to 2027-01-10T06:14:00Z
    per-run values: mean 0.9035, median 0.9040, min 0.8780, max 0.9250
    spread: SD of per-run values 0.0119; binomial SD at the mean, 1000 shots, 0.0093
  Candidate: 01JEXAMPLECAND000000000002, created 2027-01-13T06:12:00Z (48 min before as of)
    value 0.8810 (881 of 1000)
  Candidate minus group mean: -0.0225 (stated: more than 0.02 below)
  Rank: 1 of 19 group runs at or below the candidate; rank p 2/20 = 0.100 (stated rate 0.05)
  Varies within the group: simulator seed (19 distinct)
  Candidate differs from the group in: nothing reported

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

0 met, 3 not met, 0 could not be evaluated.
Sum of the stated rates in this file: 0.05 per evaluation (observable checks only).
This outcome is not stored. Limitations: --verbose or --json.
```

Exit code: 0.

The candidate is 0.0225 below the group's mean, beyond the stated shift, but one of the
group's own runs (0.878) is lower still: the group's runs differ from one another by as much,
so the condition, which asks for both, is not met.

### Example 3: could not be evaluated

Two days later, on 2027-01-15. The scheduled `qivot run` and `qivot snapshot capture` did
not run on 2027-01-14 and 2027-01-15 (the machine was off).

File: `checks/ghz-daily.toml`, unchanged from Example 2 (same SHA-256, `c40e…19b7`):

```toml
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
candidate = "newest"
candidate_max_age_hours = 36
direction = "below"
shift = 0.02
false_alarm_rate = 0.05

[[check]]
name = "cz-error"
kind = "calibration_value"
device = "ibm_example"
footprint_run = "01JEXAMPLEFOOT000000000001"
operation = "cz"
parameter = "gate_error"
unit = ""
when = "any_above"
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
qivot check checks/ghz-daily.toml --as-of 2027-01-15T07:00:00Z
```

Output:

```text
Checks in checks/ghz-daily.toml (qivot.checks.1, file sha256:c40e…19b7)
As of 2027-01-15T07:00:00Z (given)

ghz-probability: could not be evaluated
  The newest run of ghz_star on fake_example, 01JEXAMPLECAND000000000002, was created
  2027-01-13T06:12:00Z, 48 h 48 min before as of; the stated limit is 36 h.

cz-error: could not be evaluated
  The newest live capture of ibm_example, of snapshot 01JEXAMPLESNAP000000000007, is from
  2027-01-13T06:55:00Z, 48 h 5 min before as of; the stated limit is 26 h.

t1-age: could not be evaluated
  The newest live capture of ibm_example, of snapshot 01JEXAMPLESNAP000000000007, is from
  2027-01-13T06:55:00Z, 48 h 5 min before as of; the stated limit is 26 h.

0 met, 0 not met, 3 could not be evaluated.
This outcome is not stored. Limitations: --verbose or --json.
```

Exit code: 4.

Had the files said `"no_limit"`, the same candidate and snapshot would have been evaluated
again, with the outcomes of Example 2 and their times shown.

## Validation plan

Offline simulation only: no network, no IBM call, no hardware. Not run in this step. The
scripts go under `experiments/check_validation/`, are committed before they generate data
(`CLAUDE.md` step workflow, item 6), and their directory is added to the experiments `MYPYPATH`
gate. The acceptance limits below are fixed now, before any data exists. A change to the
method after data is seen is a new method version with a new validation, never a re-analysis
of the same data. Results go to this ADR's Findings.

**Generating groups with real run-to-run variation (synthetic counts).** Each run i draws its
own underlying probability p_i, then its counts k_i ~ Binomial(m, p_i). Between-run variation
is set by τ, the standard deviation of p_i, in units of the per-run sampling spread
σ_s = √(p₀(1 − p₀)/m):

- `beta`: p_i from a Beta distribution with mean p₀ and standard deviation τ (τ = 0: every
  run has p₀);
- `heavy`: logit(p_i) = logit(p₀) + s·t₃, a Student t with 3 degrees of freedom, scaled so
  that the standard deviation of p_i is τ (heavier tails than normal);
- `drift` (descriptive only, exchangeability broken on purpose): p_i rises or falls linearly
  over the group's runs, and the candidate is the next point in time.

Grid: p₀ ∈ {0.5, 0.9, 0.99}; m ∈ {100, 1000}; τ/σ_s ∈ {0, 1, 2}; for direction `below`,
(n, α) ∈ {(9, 0.10), (19, 0.05), (39, 0.05)}; for direction `either`, (n, α) ∈ {(19, 0.10),
(39, 0.05)}, the smallest groups that direction allows. That is 90 scenarios per model, 180
for `beta` and `heavy` together. Shift 0 in V1 and V2, the setting with the most false
alarms. All seeds are fixed in the script (`numpy.random.Generator(PCG64(seed))`).

**V1, false alarms when nothing changed (accept or reject).** For each `beta` and `heavy`
scenario: 20,000 trials, each with a new group and a new candidate from the same process.
Accepted if the observed rate is at most α + 4·√(α(1 − α)/20,000) in every scenario: 0.0562
for α = 0.05 and 0.1085 for α = 0.10. Four standard errors, not two or three, since the grid
has 180 scenarios and the method's true rate is at most α in each: with three, one scenario
in about 740 would exceed by chance, about one chance in five over the grid; with four, about
one in 31,000 per scenario, under one in 150 over the grid. If any scenario exceeds the limit, observable checks are not built
(build step M2c does not start) until a new method version is designed and validated.

**V1-control, pooled counts (accept or reject).** The same scenarios with the pooled method of
section d (one-sided normal test of the candidate against the merged group at α). Accepted if
the pooled method's rate exceeds 0.0562 in every scenario with τ/σ_s = 2, m = 1000 and
α = 0.05 (the normal-model value is about 0.23). This shows that the simulation contains
between-run variation large enough to matter; if it does not, V1 says nothing and the
simulation is redesigned before V1 is read.

**V2, false alarms given a fixed group (descriptive).** 500 fixed groups (n = 19, α = 0.05,
p₀ = 0.9, m = 1000, τ/σ_s = 1), 2,000 candidates each. Reports the distribution of the
per-group rate beside the Beta(1, 19) quantiles of section e (median 0.036, 90th percentile
0.114). Its mean must meet the V1 limit (0.0562); the spread is reported, not judged.

**V3, detection of a change of stated size (accept or reject).** The candidate's underlying
probability is lowered by Δ = 3σ, with σ = √(τ² + σ_s²), at p₀ = 0.9, m = 1000, n = 19,
α = 0.05, direction `below`, for τ/σ_s ∈ {0, 1, 2}, `beta` model, 20,000 trials each.
In probability, 3σ is 0.028, 0.040 and 0.064. Two settings of the shift:

- shift 0: accepted if detection is at least 0.80 in each of the three scenarios (the
  normal-model value is 0.85);
- shift 0.02 with Δ = 0.02 + 3σ: accepted if detection is at least 0.80 in each.

Detection at Δ = 1σ, 2σ and 4σ is reported beside the table of section c, descriptively. If
V3 is not accepted, the ADR's claims about group size are corrected before M2c, and the user
decides whether M2c goes ahead.

**V4, end to end through the store (accept or reject).** On a fake backend, offline:
`examples/ghz_star.py` on `fake_fez`, 1000 shots, through `RunService` into a fresh store
(`QIVOT_HOME` set to a gitignored directory). Between-run variation comes from compilation, as
in the M1.1v addendum: 200 runs with transpiler seeds 0 to 199 at optimization level 2 and
distinct simulator seeds. The script draws 2,000 trials, each a random 19 of the 200 as the
group and one other as the candidate, writes the check file, runs `qivot check --json`
through the CLI, and recomputes the outcome from the stored counts with a separate
implementation in the script. Accepted if the two agree on every trial (outcome, rank, d).
The false-alarm count is reported descriptively (the trials share runs, so it is not a
calibrated test). Also: one group with two runs sharing a simulator seed, and one candidate
sharing a seed with a group run, each must give "could not be evaluated" with the seed named.

**V5, drift (descriptive).** The `drift` model, with a trend over the group of 1σ and 2σ:
the rate at which a candidate continuing the trend meets the condition, reported to support
limitation 3, not judged.

**Runtime and size.** The synthetic part is vectorized numpy and should take minutes. V4
makes 200 runs, about 6 minutes at the M1.1v addendum's speed, and a store of about 110 MB.

## What M2 will not do

- Send email, messages or webhooks, run as a background process, or schedule itself.
- Run workloads, capture snapshots or make any network call inside `qivot check`.
- Choose devices, recommend a backend, a seed, a layout or a setting, or route workloads.
- Say why a condition was met, attribute a difference, or label a result in any other way
  than met, not met or could not be evaluated.
- Ship default limits, suggest limits, or derive limits from data.
- Store check outcomes, or control false alarms with sequential methods.
- Check the result distribution (TVD), more than one classical register, parity or
  expectation-value observables, or a candidate whose logical circuit differs from the group's
  (Q2).
- Apply a multiple-comparison correction on its own.
- Convert units, or check calibration of one device against another.
- Change the run schema, the snapshot schema, comparison rules, `ComparisonPolicy`, existing
  command output, goldens or the store; add a dependency.
- Add a hub entry (a later step, if asked for).

## Build plan

Each step is reviewed and approved separately, with the gates and the neutral-wording check.

1. **M2a: `qivot check` with calibration conditions.** The file format (`qivot.checks.1`,
   `tomllib`, frozen models), the command, exit codes 0, 2, 3, 4 and 1, the three outcomes,
   text and JSON, `--as-of`, the snapshot rule (newest live capture, `snapshot_max_age_hours`),
   the footprint from a stored run with the fake mapping, `calibration_value` and
   `calibration_age` over `FootprintAgeService`. Offline tests on the committed fixture;
   docs (`docs/architecture.md` exit-code table, README, `CLAUDE.md`, `CHANGELOG.md`); a
   manual check by the user on their own store. Useful on its own: a daily capture followed by
   a check tells the user when the qubits their circuit uses report a value or a date beyond
   their limit, or that no capture was made.
2. **M2b: the rank method and its offline validation, no command.** A pure module in
   `src/qivot/compare/` (group identity rules, shared-seed rule, rank p, difference), with
   unit tests, and the validation scripts V1, V1-control, V2, V3 and V5, committed before
   they run; results in this ADR's Findings. M2c starts only if V1 and V1-control are
   accepted; if V3 is not, the user decides whether M2c goes ahead (section "Validation
   plan").
3. **M2c: observable checks in `qivot check`.** The `observable` kind in the file, group and
   candidate rules (sections b, j), outputs, then V4 through the CLI; docs; a manual check by
   the user.

## Consequences

- **Good:** a condition is written once, in a reviewable file, and checked by a read-only
  command whose three outcomes a script can tell apart; missing and old data are visible.
- **Good:** the false-alarm rate the user writes is kept without any assumption about the
  shape of run-to-run variation, and the output shows the spread it allowed for.
- **Good:** no stored state, no schema change, no dependency.
- **Cost:** groups are large for low rates (19 runs at 0.05, 99 at 0.01, twice that in either
  direction). On hardware that is queue time and money.
- **Cost:** a fixed group makes false alarms cluster on unlucky groups (section e).
- **Cost:** a two-step schedule; the user's scheduler, not Qivot, does the notifying.
- **Known gap:** exchangeability is assumed, not checked. A group that does not contain the
  variation a candidate meets (for example, all runs from one day) makes the stated rate
  meaningless; only the printed time span hints at this.
- **Revisit when:** repeated hardware runs show how between-run variation is shaped (a
  smaller-group method may then be justified); a user asks for history-based control,
  distribution conditions or circuit changes between group and candidate; a second provider
  is added (the file names devices and parameters as the provider does).

## Weakest part

The rank method rests on exchangeability, and on hardware that is the assumption most likely
not to hold: a device drifts, and a group made last week may not contain this week's ordinary
variation. The method cannot detect this; it only prints the group's time span. The second
weakness is cost: the groups the method needs at useful rates are larger than a hardware user
may want to pay for. Evidence that would change this design: repeated hardware runs showing
stable, near-normal between-run variation (then a normal prediction bound, option 2, could
run with groups of about 10, labeled with that assumption), or users who will not keep groups
of 19 or more (then option 2, or a rolling group with history, which needs section f
revisited).

## Open questions

Recommendations as proposed; the user decides.

| # | Question | Recommendation |
|---|---|---|
| Q1 | Kinds in M2 | Calibration value and calibration age (M2a), then the named observable (M2c); the distribution deferred. |
| Q2 | May the candidate's logical circuit differ from the group's? | Not in M2: a changed circuit needs a new group, as the existing distribution gate requires identical circuits. A later key could allow it explicitly. |
| Q3 | Method | The rank of the candidate (option 3), with the user's shift. |
| Q4 | Smallest group | Exactly what the user's rate implies (section c); no other floor. |
| Q5 | Many checks | Per-check rates written by the user; the sum printed; no automatic correction. |
| Q6 | Storage | Not stored (option 1). |
| Q7 | File | TOML with `tomllib`; whole hours; `"no_limit"` written out. |
| Q8 | Command and codes | `qivot check`; 0, 3, 4, 2, 1 as in section h. |
| Q9 | `qivot test --baseline` | Dropped; `qivot check` replaces it. |
| Q10 | Candidate | `"newest"` of the group's workload and backend, whatever its status, with a required age limit; no silent fallback to older runs. |
| Q11 | Build plan | M2a, M2b, M2c, each with its own approval. |
