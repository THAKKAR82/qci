// "Try it." terminal demo: click a qivot command, watch it type, then step through notes that
// fade in under the line they explain, one at a time, before a one-line summary.
// Every screen follows the plain-text output of Qivot 0.2.0 line for line: `qivot run` and
// `qivot runs` (src/qivot/cli/app.py), `qivot show` (render_run), the `qivot compare` summary
// (render_summary.py, as in tests/golden/cli/compare/*.summary.txt) and the pre-flight
// `qivot snapshot ages --workload` report (render_ages.py, tests/golden/ages/*.summary.txt).
// Long outputs are shortened where a `⋮` line appears. The IDs, hashes and values are made up.

const section = document.querySelector(".demo");

if (section) {
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const mobile = window.matchMedia("(max-width: 767px)");
  const TYPE_MS = 30;
  const TYPE_BUDGET_MS = 1400; // long commands type faster so no command takes more than ~1.4 s
  const LINE_MS = 45;
  const NOTE_DELAY_MS = 350;
  const NOTE_MS = 2600; // how long each note stays up
  const NOTE_FADE_MS = 220;

  const RUN_A = "01M53RN4JD8M0J8K8EXZZ8WBEE";
  const RUN_B = "01M540PCBN5YP8GN6K1VWXYQDA";
  const SNAP = "01M5D2K7Q0V8T3XN4HC6W1R9BF";
  const BACKEND = "fake_fez";

  // A line is a list of [text, class] segments; `hi` marks the highlighted lines.
  const t = (text, cls = "") => [text, cls];
  const plain = (text, cls = "", hi = false) => ({ parts: [t(text, cls)], hi });
  const wrap = (line) => ({ ...line, wrap: true });
  const muted = (text, hi = false) => plain(text, "muted", hi);
  const more = muted("  ⋮");

  const COMMANDS = {
    run: {
      typed: `qivot run bell.py --backend ${BACKEND} --seed 7 --seed-simulator 8`,
      lines: [
        plain(RUN_B, "", true),
        { parts: [t("Run succeeded. Inspect it with: ", "muted"), t(`qivot show ${RUN_B}`)], hi: true },
      ],
      notes: [
        { at: RUN_B, text: "Every run gets a permanent ID. Qivot never edits or deletes a record." },
        { at: "Run succeeded", text: "Stored: the code, settings, circuits, calibration and counts." },
      ],
      callout: "Saved for good: code, settings, circuits, calibration and results.",
    },
    runs: {
      typed: "qivot runs",
      lines: [
        muted("RUN ID                      CREATED (UTC)        STATUS     WORKLOAD          BACKEND             COMMIT"),
        plain(`${RUN_B}  2026-12-26 14:07:35  succeeded  bell              ${BACKEND}            26b57305c3`, "", true),
        plain(`${RUN_A}  2026-12-26 13:52:10  succeeded  bell              ${BACKEND}            26b57305c3`, "", true),
        plain(`01M53RG3Q6KGR4B9YWPE1MGERZ  2026-12-26 13:44:21  failed     ghz_star_5        ${BACKEND}            c507fae415`),
      ],
      notes: [
        { at: "RUN ID", text: "One row per run, newest first." },
        { at: RUN_B, text: "The same workload, bell, run twice on the same simulator." },
        { at: "failed", text: "Failed runs are kept too, with the stage where they stopped." },
      ],
      callout: "The same program, run twice. Newest first, and failed runs are kept too.",
    },
    show: {
      typed: "qivot show latest",
      lines: [
        muted(`run: latest -> ${RUN_B}`),
        plain(`Run ${RUN_B}`),
        plain("  status:     succeeded"),
        plain("  schema:     v1 (version 0.2.0)"),
        plain("Workload:"),
        plain("  name: bell  entrypoint: build"),
        plain("  source sha256: 9a3e07d14b2c58f1e6a0c77d2b95e4f03c81a6d9e2f74b0c5a18d3e6f9b27c41", "", true),
        plain("Provenance:"),
        plain("  git: commit=26b57305c3e18d0a4f92b6c1d7e3a5f08b4c2e91 branch=main dirty=False remote=-", "", true),
        plain("  python: CPython 3.13.9 on macOS-15.2-arm64-arm-64bit"),
        more,
        plain("Backend snapshot:"),
        plain("  source: static_fake  (frozen fake calibration data, NOT live hardware)", "", true),
        plain("Compilation:"),
        plain("  config: optimization_level=2 seed_transpiler=7"),
        plain("  layout: initial=[3, 2] final=[3, 2]", "", true),
        plain("Execution:"),
        plain("  config: shots=1000 seed_simulator=8"),
        plain("Result (measured, total_shots=1000):"),
        plain("  c: 00=488, 11=471, 01=22, 10=19", "", true),
        more,
      ],
      notes: [
        { at: "source sha256", text: "A hash of the workload file, so any edit to the code shows up." },
        { at: "git: commit", text: "The commit it came from, and whether the tree was clean." },
        { at: "static_fake", text: "The calibration it ran against: here, a simulator's frozen copy." },
        { at: "layout: initial", text: "The physical qubits the compiler chose." },
        { at: "c: 00=", text: "What was measured." },
      ],
      callout: "One record per run: which code, which qubits, which calibration, which answer.",
    },
    // Pre-flight: compile a workload offline against a stored calibration snapshot of ibm_fez.
    ages: {
      typed: "qivot snapshot ages ibm_fez:latest --workload bell.py --seed 7 --as-of 2026-12-26T15:00:00Z",
      lines: [
        muted(`snapshot: ibm_fez:latest -> ${SNAP}`),
        plain("Calibration ages for the footprint of workload bell.py:build (pre-flight for ibm_fez)"),
        plain("Oldest: qubit T2, 31.2 h old as of 2026-12-26 15:00:00Z (22.9 h at capture), on qubit 3.", "", true),
        plain("Pre-flight, compiled offline and not executed: 2 qubits (2, 3); 1 two-qubit gate;", "", true),
        plain("  transpiler seed 7 (given); optimization level 2. Another seed can choose other qubits.", "", true),
        plain(`snapshot ${SNAP}: ibm_fez 1.3.41, calibrated 2026-12-26 06:11:48Z`),
        plain("  first live capture 2026-12-26 06:40:02Z (1 live capture, 0 lookups)"),
        plain("as of 2026-12-26 15:00:00Z (given); capture to as-of 8.3 h"),
        plain("status: complete"),
        plain(""),
        plain("Oldest age per parameter group (medians and interval series: --verbose):"),
        muted("  group                   n  at capture     as of  stored interval, upper bound  held by"),
        plain("  cz gate_error           1       6.8 h    15.1 h  not enough history (0 of 1)   cz(3,2)"),
        plain("  qubit T1                2      21.4 h    29.7 h  not enough history (0 of 2)   qubits 2, 3"),
        plain("  qubit T2                2      22.9 h    31.2 h  not enough history (0 of 2)   qubit 3", "", true),
        plain("  qubit readout_error     2       1.1 h     9.4 h  not enough history (0 of 2)   qubits 2, 3"),
        more,
        plain("An age says when the provider dated a value, not how close the value is to the device's present"),
        plain("  behavior."),
      ],
      notes: [
        { at: "Pre-flight, compiled", text: "Compiled offline against a stored calibration snapshot. Nothing runs." },
        { at: "Oldest:", text: "The oldest value on those qubits, and how old it is." },
        { at: "qubit T2                2", text: "Every parameter group: its age at capture, and now." },
      ],
      callout: "Before anything runs: which qubits your program would use, and how old their calibration is.",
    },
  };

  // `qivot compare 'latest~1' latest`: the default summary. Each scenario sets the sections.
  const sectionLine = (name, status, detail = "", hi = false) => ({
    parts: [t(`  ${name}: `), t(status, status === "unchanged" ? "muted" : "changed"), t(detail ? ` ${detail}` : "")],
    hi,
    wrap: true,
  });
  const SECTIONS = ["source", "environment", "logical circuit", "compilation", "execution", "backend", "physical footprint", "hardware (footprint-scoped)", "result distribution"];

  const SCENARIOS = {
    code: {
      status: "changed",
      changed: {
        source: ["changed", "(source_sha256)"],
        "logical circuit": ["changed", "(op_counts, qasm3_sha256)"],
        compilation: ["changed", "(transpiled.size, transpiled.op_counts, transpiled.qasm3_sha256)"],
        execution: ["changed", "(seed_simulator)"],
        "physical footprint": ["changed", "(operation counts)"],
        "result distribution": ["changed"],
      },
      hi: ["source", "logical circuit"],
      result: ["  tvd = 0.1125 [calculated]", "  hellinger_distance = 0.1047 [calculated]", "  sampling floor of tvd: p95 0.0398, Monte Carlo p = 0.0005 [statistical]"],
      resultHi: [2],
      notes: [
        { at: "source: changed", text: "The workload file changed." },
        { at: "logical circuit: changed", text: "So the circuit itself changed." },
        { at: "Monte Carlo p", text: "Chance alone almost never produces a gap this large." },
      ],
      callout: "The code was edited, and the gap is far larger than chance alone would produce.",
    },
    qubits: {
      status: "partially_comparable",
      changed: {
        compilation: ["changed", "(seed_transpiler, initial_layout, final_layout, transpiled.qasm3_sha256)"],
        execution: ["changed", "(seed_simulator)"],
        "physical footprint": ["changed", "(qubits, measured_qubits, initial_layout, final_layout, operations)"],
        "hardware (footprint-scoped)": ["partially_comparable:", "physical footprints differ: relevant_hardware_changed is undetermined; calibration is compared only for physical resources present on both sides"],
        "result distribution": ["changed"],
      },
      hi: ["compilation", "physical footprint", "hardware (footprint-scoped)"],
      hardwareNote: true,
      result: ["  tvd = 0.031 [calculated]", "  hellinger_distance = 0.0362 [calculated]", "  sampling floor of tvd: p95 0.0401, Monte Carlo p = 0.204 [statistical]"],
      resultHi: [],
      notes: [
        { at: "compilation: changed", text: "A different transpiler seed…" },
        { at: "physical footprint: changed", text: "…put the program on different physical qubits." },
        { at: "hardware (footprint-scoped)", text: "So calibration is compared only on the qubits both runs share." },
      ],
      callout: "Same code, different qubits. Qivot compares hardware data only for the qubits both runs used.",
    },
    chance: {
      status: "changed",
      changed: {
        execution: ["changed", "(seed_simulator)"],
        "result distribution": ["changed"],
      },
      hi: ["execution"],
      result: ["  tvd = 0.017 [calculated]", "  hellinger_distance = 0.0213 [calculated]", "  sampling floor of tvd: p95 0.0398, Monte Carlo p = 0.612 [statistical]"],
      resultHi: [0, 2],
      notes: [
        { at: "source: unchanged", text: "Same code, same compiler, same qubits." },
        { at: "execution: changed", text: "Only the sampling seed differs." },
        { at: "Monte Carlo p", text: "A gap this size is common from chance alone." },
      ],
      callout: "Only the sampling seed differed, and the gap is well within what chance alone produces.",
    },
    missing: {
      status: "partially_comparable",
      changed: {
        "logical circuit": ["changed", "(qasm3_sha256)"],
        compilation: ["unavailable:", "candidate run has no compilation record"],
        execution: ["unavailable:", "candidate run has no execution record"],
        backend: ["unavailable:", "candidate run has no backend"],
        "physical footprint": ["unavailable:", "candidate footprint unavailable: run has no compilation record"],
        "hardware (footprint-scoped)": ["unavailable:", "candidate run has no backend snapshot"],
        "result distribution": ["unavailable"],
      },
      hi: ["compilation", "execution", "result distribution"],
      candidateBackend: "-",
      result: ["  note: candidate run has no successful result"],
      resultHi: [0],
      notes: [
        { at: "compilation: unavailable", text: "The second run stopped before it compiled." },
        { at: "result distribution: unavailable", text: "Qivot says what it can't compare, instead of guessing." },
      ],
      callout: "The second run failed before it compiled. Qivot says what it can't compare instead of guessing.",
    },
  };

  function compareCommand(name) {
    const s = SCENARIOS[name];
    const sections = SECTIONS.map((key) => {
      const [status, detail] = s.changed[key] || ["unchanged"];
      return sectionLine(key, status, detail, s.hi.includes(key));
    });
    const lines = [
      muted(`baseline: latest~1 -> ${RUN_A}`),
      muted(`candidate: latest -> ${RUN_B}`),
      plain("Comparison sha256:5c0d8e21f4a9b7c3e6d1f08a2b4c9e7d3a1f6b8c0e2d4f9a7b3c5e1d8f0a2c46"),
      plain(`  baseline:  ${RUN_A}  ${BACKEND}`),
      plain(`  candidate: ${RUN_B}  ${s.candidateBackend || BACKEND}`),
      { parts: [t("  status:    "), t(s.status, "changed")] },
      plain("Sections (deltas are candidate minus baseline):"),
      ...sections,
      ...(s.hardwareNote ? [wrap(muted("  note: relevant hardware is the calibration of the physical resources the workload used; it is not a claim that a parameter affects the result"))] : []),
      plain("Result distribution:"),
      ...s.result.map((text, i) => wrap(plain(text, "", s.resultHi.includes(i)))),
      ...(s.result.length > 1 ? [more] : []),
      muted("Full detail: rerun with --verbose. Machine-readable: --json."),
    ];
    return { typed: "qivot compare 'latest~1' latest", lines, notes: s.notes, callout: s.callout };
  }

  const buttons = [...section.querySelectorAll("[data-cmd]")];
  const chips = [...section.querySelectorAll("[data-scenario]")];
  const scenarioGroup = section.querySelector(".demo-scenarios");
  const viewport = section.querySelector(".term-viewport");
  const body = section.querySelector(".term-body");
  const live = section.querySelector("[data-term-live]");
  const callout = section.querySelector(".term-callout");
  const calloutText = callout.querySelector("[data-callout-text]");
  let scenario = "code";
  let token = 0;
  let autoPlayed = false;

  const wait = (ms, my) => new Promise((resolve, reject) => setTimeout(() => (my === token ? resolve() : reject(new Error("cancelled"))), ms));

  function lineElement(line) {
    const el = document.createElement("div");
    el.className = "term-line";
    for (const [text, cls] of line.parts) {
      const span = document.createElement("span");
      span.textContent = text;
      if (cls) span.className = `t-${cls}`;
      el.append(span);
    }
    if (line.hi) el.dataset.hi = "";
    if (line.wrap) el.classList.add("term-wrap");
    return el;
  }

  function promptLine() {
    const el = document.createElement("div");
    el.className = "term-line term-prompt";
    el.innerHTML = '<span class="t-muted">$ </span><span class="term-typed"></span><span class="term-cursor" aria-hidden="true"></span>';
    return el;
  }

  function showCallout(text, { muted = false } = {}) {
    calloutText.textContent = text;
    callout.classList.toggle("is-muted", muted);
  }

  // A note opens up directly under the line it explains, pushing the lines below it down, so it
  // never covers output. It folds away again before the next one opens.
  let note = null;

  function hideNote() {
    if (!note) return;
    const el = note;
    note = null;
    el.classList.remove("is-visible");
    setTimeout(() => el.remove(), NOTE_FADE_MS + 80);
  }

  function placeNote(line, text) {
    const el = document.createElement("div");
    el.className = "term-note";
    el.textContent = text;
    line.after(el);
    void el.offsetHeight; // start the open transition from the closed state
    el.classList.add("is-visible");
    note = el;
    // Keep the note in view when the output is taller than the window.
    const overflow = line.offsetTop + line.offsetHeight + 72 - body.clientHeight;
    if (overflow > body.scrollTop) body.scrollTop = overflow;
  }

  function focusLines(lines, targets) {
    for (const el of lines) {
      if (targets.includes(el)) el.dataset.hi = "";
      else delete el.dataset.hi;
    }
  }

  async function play(spec) {
    const my = ++token;
    hideNote();
    showCallout("Running…", { muted: true });
    body.classList.add("is-clearing");
    if (!reducedMotion.matches) await wait(150, my);
    body.replaceChildren();
    body.classList.remove("is-clearing", "has-highlight");

    const prompt = promptLine();
    body.append(prompt);
    const typed = prompt.querySelector(".term-typed");
    if (reducedMotion.matches) typed.textContent = spec.typed;
    else {
      const perChar = Math.min(TYPE_MS, TYPE_BUDGET_MS / spec.typed.length);
      for (const char of spec.typed) { typed.textContent += char; await wait(perChar, my); }
    }
    prompt.querySelector(".term-cursor").remove();

    const lines = spec.lines.map(lineElement);
    for (const el of lines) {
      body.append(el);
      body.scrollTop = body.scrollHeight; // keep the newest line in view when the output is taller than the window
      if (!reducedMotion.matches) await wait(LINE_MS, my);
    }
    const idle = promptLine();
    idle.querySelector(".term-typed").remove();
    body.append(idle);

    // Announce the final output once, not each character.
    live.textContent = `${spec.typed}. ${spec.lines.map((l) => l.parts.map((p) => p[0]).join("").replace(/[─│┌┐└┘├┤┼]/g, " ").replace(/\s+/g, " ").trim()).filter(Boolean).join(". ")}. ${spec.callout}`;

    body.classList.add("has-highlight");
    const highlighted = lines.filter((el) => el.hasAttribute("data-hi"));
    if (reducedMotion.matches) return showCallout(spec.callout);

    // Walk through the notes: light up one line, fade its note in, hold, fade out.
    const steps = (spec.notes || [])
      .map((step) => ({ ...step, target: lines.find((el) => el.textContent.includes(step.at)) }))
      .filter((step) => step.target);
    for (const [i, step] of steps.entries()) {
      const { target } = step;
      showCallout(`Step ${i + 1} of ${steps.length}`, { muted: true });
      await wait(NOTE_DELAY_MS, my);
      focusLines(lines, [target]);
      placeNote(target, step.text);
      live.textContent = step.text;
      await wait(NOTE_MS, my);
      hideNote();
      await wait(NOTE_FADE_MS, my);
    }
    focusLines(lines, highlighted);
    showCallout(spec.callout);
  }

  // Guide people through the tour: once a command finishes, highlight the next one they haven't run
  // (run → runs → show → compare → ages), then the compare scenarios they haven't tried.
  const ORDER = ["run", "runs", "show", "compare", "ages"];
  const playedCommands = new Set();
  const playedScenarios = new Set();

  function clearHint() {
    [...buttons, ...chips].forEach((el) => el.classList.remove("is-next"));
  }

  function suggestNext(cmd) {
    clearHint();
    const start = ORDER.indexOf(cmd);
    const nextCommand = [...ORDER.slice(start + 1), ...ORDER.slice(0, start)].find((c) => !playedCommands.has(c));
    if (nextCommand) {
      buttons.find((b) => b.dataset.cmd === nextCommand).classList.add("is-next");
      return;
    }
    // Every command has run: point at the next untried scenario (or back at compare to reach them).
    const nextChip = chips.find((c) => !playedScenarios.has(c.dataset.scenario));
    if (!nextChip) return;
    if (cmd === "compare") nextChip.classList.add("is-next");
    else buttons.find((b) => b.dataset.cmd === "compare").classList.add("is-next");
  }

  function select(cmd, { fromUser = true } = {}) {
    buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.cmd === cmd)));
    scenarioGroup.hidden = cmd !== "compare";
    if (fromUser) autoPlayed = true;
    clearHint();
    playedCommands.add(cmd);
    if (cmd === "compare") playedScenarios.add(scenario);
    const spec = cmd === "compare" ? compareCommand(scenario) : COMMANDS[cmd];
    play(spec).then(() => suggestNext(cmd)).catch(() => {});
  }

  buttons.forEach((b) => b.addEventListener("click", () => select(b.dataset.cmd)));
  chips.forEach((chip) => chip.addEventListener("click", () => {
    scenario = chip.dataset.scenario;
    chips.forEach((c) => c.setAttribute("aria-pressed", String(c === chip)));
    select("compare");
  }));

  // Idle prompt with a blinking cursor until something plays.
  body.append(promptLine());

  // Auto-play `qivot compare` (Code edited) once, the first time the terminal is half visible.
  new IntersectionObserver(([entry], observer) => {
    if (entry.intersectionRatio < 0.5 || autoPlayed) return;
    observer.disconnect();
    autoPlayed = true;
    select("compare", { fromUser: false });
  }, { threshold: 0.5 }).observe(viewport);
}
