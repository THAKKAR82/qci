# ADR 0010: Rename to Qivot, keeping every stored identifier

- **Status:** Accepted (2026-12-24), with the user's approval of the identifier inventory and
  answers: the R1b per-user directory gets the same note as `./.qci`; `PLAN.md` is renamed
  only in its current and forward sections; `QCIError`, the test variables and the site's
  "Bloq" brand are renamed; and notes go only in prose Markdown files.
- **Date:** 2026-12-24
- **Milestone:** a chore between R1b and R1c (`PLAN.md`). Branch `chore/rename-qivot`, from
  `main` at `18ae462` (R1b, squash-merged; its tree is identical to `d00af53`).

## Context

The product was called QCI, distributed as `bloq-qci`, run as `qci` and imported as `qci`; the
landing page in `site/` called it Bloq. Before the first upload to TestPyPI (R1c), the product
takes one name: Qivot. No version has been published, so the distribution, the command and the
import package can change without breaking any user's install.

Records cannot change the same way. Runs and snapshots are immutable (ADR 0003), stored in
`qci.db` files on users' and developers' machines, and several identifiers inside them, or
hashed into comparison IDs, start with `qci`. Renaming those would make existing stores look
damaged or of another version, and would change every comparison ID for the same inputs.

## Decision

### Renamed

| Before | After |
|---|---|
| distribution `bloq-qci` | `qivot` (wheel `qivot-0.1.0-py3-none-any.whl`, sdist `qivot-0.1.0.tar.gz`) |
| command `qci` | `qivot` |
| import package `qci` (`src/qci/`) | `qivot` (`src/qivot/`, moved with `git mv`) |
| `QCI_HOME` | `QIVOT_HOME`, with `QCI_HOME` honored as a fallback (below) |
| per-user directory `.../qci` | `.../qivot` (`~/Library/Application Support/qivot`, `%LOCALAPPDATA%\qivot`, `$XDG_DATA_HOME/qivot` or `~/.local/share/qivot`) |
| product name "QCI" in CLI text, messages, docstrings and the comparison limitations | "Qivot" |
| site brand "Bloq", and its session key `bloq-sphere-hint` | "Qivot", `qivot-sphere-hint` |
| `NOTICE` and `AUTHORS`: "The QCI Authors" | "The Qivot Authors" |
| `QCIError` | `QivotError` |
| test variables `QCI_REGENERATE_GOLDEN`, `QCI_DIST_DIR` | `QIVOT_REGENERATE_GOLDEN`, `QIVOT_DIST_DIR` |
| in-process workload module prefix `qci_workload_` | `qivot_workload_` (never stored) |

### Kept, and why

- **Stored or hashed identifiers.** `qci.compare.v3` (`ComparisonPolicy.version`, part of the
  policy hash), `qci.compare.engine.4` (`ENGINE_VERSION`), `qci.compare.snapshot.1`,
  `qci.compare.run_snapshot.1` (hashed into their comparison IDs), `qci.snapshot.backfill.1`
  (stored per lookup), `qci.summary.magnitude` (the summary's method), and the experiments'
  `qci.m15d.analysis.1`, `qci.m15d.manifest.1` and `qci.d21.verify.3`. They identify methods,
  not the product; renaming one is a method change, made only with its own version bump.
- **The `qci` environment key and `Run.qci_version`.** Every stored run records its package
  version under the key `qci`, and snapshots do the same. The key stays `qci` and now holds
  the version of the `qivot` distribution, so runs before and after the rename compare their
  versions under one key.
- **The `qci.db` file name.** Every existing store keeps working where it is.
- **Data directories** that exist on disk (`./.qci`, `.qci-exp`, `.qci-exp-addendum`,
  `~/.qci-live`, `~/qci-m15d` and similar) and their `.gitignore` entries.
- **Accepted ADRs 0001 to 0009 and `docs/experiments/`.** They are records of decisions and
  experiments as made. Each prose file gets one line under its title saying it uses the
  former names. The M1.5d results file, copied verbatim from the analysis output, and the
  data manifest CSV are not edited; the note in the design document that links them covers
  them.
- **The repository URL** (`github.com/THAKKAR82/qci`) in `site/site-config.js`: the
  repository is not renamed here.

  *Dated note (2026-12-26):* the GitHub repository is now `THAKKAR82/qivot`. The links in
  `site/site-config.js` were updated on the branch `docs/m1.6e-estimate-design`. The text above
  records the decision as made on 2026-12-24 and is left unchanged.

### Store variable and stores from earlier versions

`QIVOT_HOME` names the store directory. When it is unset or empty, `QCI_HOME` is honored.
When both are set and name different directories, `QIVOT_HOME` wins, and `qivot where` says
on stderr that `QCI_HOME` was ignored.

When neither variable is set, every command prints a note on stderr for each store from an
earlier version: `./.qci/qci.db` in the current directory (before R1, ADR 0009 section 3) and
`qci.db` in the R1b per-user `qci` directory. The note names every such store, with an
`export QIVOT_HOME=...` line for each, and `qivot doctor` reports each as a `note` with its
health. Nothing is moved or copied.

### README quickstart

ADR 0009's quickstart stays as accepted. The README's quickstart is that text with this map
applied, which `tests/test_readme.py` checks: `bloq-qci` to `qivot`, `qci-env` to `qivot-env`,
and the command `qci` to `qivot`.

### Not decided here

The PyPI name `qivot` returned 404 on 2026-12-24 (checked by the user): no project existed
then. R1c checks it again on PyPI and TestPyPI immediately before the first upload.

## Findings

Checked on 2026-12-24, offline. A store was written with the code before the rename
(`18ae462`) and read with the renamed code:

- **Store A** (via `QCI_HOME`): two `fake_fez` runs of `examples/bell.py` and the committed
  `ibm_fez` snapshot. SHA-256 `55a06b75e8dea45fed1c31ad0c38e9b69daa839b6859beb9bf0f0cfb7ad1d78d`
  before, and the same after `qivot runs`, `show`, `compare`, `snapshot compare`,
  `snapshot compare-run`, `where` and `doctor` (all runs and snapshots healthy). The same
  commands through `QCI_HOME` alone gave the same output.
- **Comparison IDs**, before and after: `qivot compare` (with `--observable bell=00,11`)
  `sha256:28452cb4…6eac567b`, `qivot snapshot compare` `sha256:efd03ea4…4543bed`,
  `qivot snapshot compare-run` `sha256:5680ac0a…6898f61f`, identical. `runs`, `show --json`,
  `compare --json` and the comparison text were byte-identical. The snapshot comparison JSON
  differed in one line and the run-to-snapshot JSON in four, each a limitation whose prose
  says "QCI" and now says "Qivot".
- **Store B**, written to the R1b per-user directory `.../qci` with no variable set: SHA-256
  `131f932bf4e93578660950203eb7c6512048d859177079e8f36dcbaf8d169dc3` before and after. With no
  variable set, `qivot runs` printed the note naming it and read the new, empty default
  store; `qivot doctor` reported it as a healthy legacy store; with `QIVOT_HOME` set to it,
  `qivot runs` listed its run. No `qivot` directory was created by these read-only commands.
- **Goldens.** The service-level goldens in `tests/golden/compare/` are unchanged. In
  `tests/golden/cli/`, the JSON files differ only in the same limitation prose: one line in
  each `snapshot_compare/*.json` and four in each `compare_run/*.json`; every ID is the same.
  `tests/test_rename.py` pins the policy hash and three comparison IDs computed with the code
  before the rename.
- **One stored identifier was nearly renamed.** The import rewrite renamed
  `qci.compare.run_snapshot.1`, since `qci.compare.run_snapshot` is also a module path; the
  compare-run goldens caught it, and it was restored before commit.

## Consequences

- **Good:** one name everywhere a user looks, before anything is published. Existing stores,
  records and comparison IDs are unchanged.
- **Cost:** identifiers inside records keep the former name, so `qci` appears in JSON output
  (`qci.compare.v3`, the `qci` package key) and in the store file name. This ADR records why.
- **Cost:** `QCI_HOME` stays honored. Removing it would be a separate, reviewed change.
