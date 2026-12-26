"""Human-readable rendering of a FootprintAgeReport (ADR 0011, section 6).

The summary puts the oldest value first and prints ages of 48 h or more in days, shorter ones
in hours, each with one decimal. Its table fits in 100 columns for typical holders, with the
range of the group's median stored intervals in one column labeled as an upper bound.
``--verbose`` adds every entry, median, resource, exclusion and interval series, with hours
and seconds as in the JSON. Every age and interval carries its unit.
"""

import textwrap
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from qivot.domain.ages import (
    MINIMUM_DATES,
    AgeEntry,
    AgeGroup,
    AgeReportStatus,
    ExcludedEntry,
    FootprintAgeReport,
    FootprintCompilationSource,
    FootprintRunSource,
    HistoryCoverage,
    HistoryWindow,
    IntervalSeries,
    OldestAge,
    UnavailableResource,
)
from qivot.domain.comparison import FootprintStatus, ResourceKind
from qivot.domain.metric import Metric

FOOTER = "Full detail: rerun with --verbose. Machine-readable: --json."
HEADINGS = ("group", "n", "at capture", "as of", "stored interval, upper bound", "held by")
LEFT = {0, 4}
"""Text columns; the others are right-aligned."""
INTERVAL_NOTE = (
    "stored interval: range of the median intervals between distinct dates of the group's",
    f"  series with at least {MINIMUM_DATES} dates (k of n series); each is an upper bound on "
    "the provider's interval.",
)
NOT_SEEN = "a re-measurement between two stored snapshots is not seen"
WINDOW_HINT = (
    "Snapshots stored at uneven spacing can lengthen these intervals; use --history-days N to "
    "choose a window."
)
"""Printed when --history-days is not given and the table shows at least one stored interval,
whatever the spacing: no threshold (amendment f, item 7, as revised after the M1.6d live
check)."""
WIDTH = 100
NBSP = "\u00a0"
"""Keeps a name and its count on one line when wrapping; printed as a space."""
"""Every summary line outside the table is wrapped at this width."""
DAYS_FROM_SECONDS = 48 * 3600
AGE_NOTE = (
    "An age says when the provider dated a value, not how close the value is to the device's "
    "present behavior."
)


def _time(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%SZ") if value else "unknown"


def _hours(m: Metric | None) -> str:
    return "none" if m is None else f"{m.value / 3600:.1f} h"


def _age(m: Metric | None) -> str:
    """Days with one decimal from 48 h on, otherwise hours with one decimal."""
    if m is None:
        return "none"
    if abs(m.value) >= DAYS_FROM_SECONDS:
        return f"{m.value / 86400:.1f} days"
    return f"{m.value / 3600:.1f} h"


def _hours_and_seconds(m: Metric | None) -> str:
    return "none" if m is None else f"{m.value / 3600:.1f} h ({m.value:.0f} s)"


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {plural or word + 's'}"


def resource_label(kind: ResourceKind | str, operation: str | None, qubits: Sequence[int]) -> str:
    if kind == ResourceKind.QUBIT:
        return f"qubit {qubits[0]}"
    if kind == "unscoped":
        return "provider data not scoped to resources"
    return f"{operation}({','.join(str(q) for q in qubits)})"


def group_label(g: AgeGroup) -> str:
    return f"{g.operation or 'qubit'} {g.parameter}"


def _holders(g: AgeGroup, oldest: OldestAge | None) -> str:
    if oldest is None:
        return "none"
    return ", ".join(resource_label(g.resource_kind, g.operation, r) for r in oldest.resources)


def held_by(
    kind: ResourceKind, operation: str | None, resources: Sequence[Sequence[int]], total: int
) -> str:
    """``all 5 qubits`` when every footprint resource of the group holds it, otherwise the
    resources, as ``qubits 141, 143`` or ``cz(142,141), cz(143,144)``."""
    if total > 1 and len(resources) == total:
        return (
            f"all {total} qubits"
            if kind == ResourceKind.QUBIT
            else f"all {total} {operation} gates"
        )
    if kind == ResourceKind.QUBIT:
        numbers = ", ".join(str(r[0]) for r in resources)
        return f"qubit {numbers}" if len(resources) == 1 else f"qubits {numbers}"
    return ", ".join(resource_label(kind, operation, r) for r in resources)


def _short_holders(g: AgeGroup, oldest: OldestAge | None) -> str:
    if oldest is None:
        return "none"
    return held_by(g.resource_kind, g.operation, oldest.resources, g.footprint_resources)


def _gaps(g: AgeGroup) -> list[str]:
    found = []
    if g.not_reported:
        holders = held_by(g.resource_kind, g.operation, g.not_reported, g.footprint_resources)
        found.append(f"not reported by {holders}")
    for count, what in (
        (g.no_date, "no date"),
        (g.date_after_capture, "dated after the first live capture"),
        (g.date_after_as_of, "dated after as of"),
    ):
        if count:
            found.append(f"{_plural(count, 'entry', 'entries')} {what}")
    return found


def _value(e: AgeEntry) -> str:
    if e.value is None:
        return "value unavailable"
    return f"{e.value} {e.unit}" if e.unit else f"{e.value} [no unit]"


def _footprint_line(report: FootprintAgeReport) -> str:
    fp = report.footprint
    if not fp.qubits and not fp.operations:
        return f"footprint: {fp.status.value}"
    counts: dict[str, int] = {}
    for op in fp.operations:
        counts[op.name] = counts.get(op.name, 0) + 1
    ops = ", ".join(f"{name}{NBSP}{n}" for name, n in sorted(counts.items()))
    qubits = ", ".join(str(q) for q in fp.qubits)
    return (
        f"footprint: {_plural(len(fp.qubits), 'qubit')} ({qubits}); "
        f"{_plural(len(fp.operations), 'operation')} on distinct qubits ({ops})"
    )


def _first_live(report: FootprintAgeReport) -> str:
    first = report.snapshot.first_live_capture_at
    return _time(first) if first else "none"


def _oldest_lines(report: FootprintAgeReport) -> list[str]:
    """The answer first: the oldest value, its age as of, its age at capture, its holders."""
    if not report.oldest_overall:
        return [f"Oldest: none reported (status {report.status.value})."]
    groups = {(g.resource_kind, g.operation, g.parameter): g for g in report.groups}
    lines = []
    for o in report.oldest_overall:
        g = groups[(o.resource_kind, o.operation, o.parameter)]
        capture = (
            f"{_age(o.age_at_capture)} at capture" if o.age_at_capture else "no age at capture"
        )
        lines.append(
            f"Oldest: {o.operation or 'qubit'} {o.parameter}, {_age(o.age_at_as_of)} old as of "
            f"{_time(report.as_of)} ({capture}), on "
            f"{held_by(o.resource_kind, o.operation, o.resources, g.footprint_resources)}."
        )
    return lines


def _fake_note(report: FootprintAgeReport) -> tuple[str | None, set[str]]:
    """One short line for the mapping and fake-layout notes, and the notes it replaces."""
    src, device = report.footprint_source, report.snapshot.backend_name
    if not isinstance(src, FootprintRunSource):
        return None, set()
    mapping = src.device_mapping
    replaced = {n for n in report.notes if n.startswith("This footprint was chosen when compiling")}
    if mapping:
        replaced.add(
            f"{mapping.fake} is the fake built from {mapping.device} calibration ({mapping.source})"
        )
    if not replaced:
        return None, replaced
    calibrated = src.calibrated_at.strftime("%Y-%m-%d") if src.calibrated_at else "date unknown"
    built = f", the fake of {mapping.device} in {mapping.source}" if mapping else ""
    return (
        f"note: qubits chosen when compiling for {src.backend_name}{built}, from the fake's "
        f"calibration ({calibrated}); a compilation for {device} now can choose others.",
        replaced,
    )


def _workload_label(src: FootprintCompilationSource) -> str:
    w = src.workload
    return f"{Path(w.source_path).name}:{w.entrypoint}"


def _title(report: FootprintAgeReport) -> str:
    src = report.footprint_source
    if isinstance(src, FootprintRunSource):
        return (
            f"Calibration ages for the footprint of run {src.run_id} "
            f"({src.backend_name or 'no backend'})"
        )
    return (
        f"Calibration ages for the footprint of workload {_workload_label(src)} (pre-flight "
        f"for {src.backend_name})"
    )


def compilation_line(report: FootprintAgeReport) -> list[str]:
    """For a pre-flight report, what was compiled and how, right after the "Oldest" line
    (amendment f)."""
    src, fp = report.footprint_source, report.footprint
    if not isinstance(src, FootprintCompilationSource):
        return []
    config = src.compile_config
    seed = f"transpiler seed {config.seed_transpiler} ({src.seed_transpiler_source})"
    level = f"optimization level {config.optimization_level}"
    if src.transpiled is None:
        return [f"Pre-flight: not compiled ({seed}, {level}); nothing was executed."]
    if fp.status is not FootprintStatus.AVAILABLE:
        chosen = f"no footprint ({fp.status.value})"
    else:
        qubits = ", ".join(str(q) for q in fp.qubits)
        gates = _plural(src.transpiled.two_qubit_gate_count, "two-qubit gate")
        chosen = f"{_plural(len(fp.qubits), 'qubit')} ({qubits}); {gates}"
    return [
        f"Pre-flight, compiled offline and not executed: {chosen}; {seed}; {level}. "
        "Another seed can choose other qubits."
    ]


def _header(report: FootprintAgeReport) -> list[str]:
    s = report.snapshot
    fake_note, replaced = _fake_note(report)
    lines = [
        _title(report),
        *_oldest_lines(report),
        *compilation_line(report),
        f"snapshot {s.snapshot_id}: {s.backend_name} {s.backend_version or ''}".rstrip()
        + f", calibrated {_time(s.calibrated_at)}",
        f"  first live capture {_first_live(report)} "
        f"({_plural(s.live_captures, 'live capture')}, {_plural(s.lookup_captures, 'lookup')})",
        f"as of {_time(report.as_of)} ({report.as_of_source}); capture to as-of "
        f"{_age(report.capture_to_as_of)}",
        f"status: {report.status.value}",
    ]
    if report.reason:
        lines.append(f"reason: {report.reason}")
    if report.age_at_capture_unavailable_reason:
        lines.append(f"ages at capture: {report.age_at_capture_unavailable_reason}")
    if fake_note:
        lines.append(fake_note)
    lines += [f"note: {n}" for n in report.notes if n not in replaced]
    lines.append(_footprint_line(report))
    return lines


def interval_range(g: AgeGroup) -> str:
    """The range of the group's median stored intervals, with how many of its series have
    enough history: ``24.5 h to 25.8 h (5 of 5)``."""
    h = g.history
    if h is None:
        return "not read"
    counts = f"({h.series_with_enough_history} of {len(h.series)})"
    low, high = h.median_interval_min, h.median_interval_max
    if low is None or high is None:
        return f"not enough history {counts}"
    if _age(low) == _age(high):
        return f"{_age(low)} {counts}"
    return f"{_age(low)} to {_age(high)} {counts}"


def _table(groups: Sequence[AgeGroup]) -> list[str]:
    rows = [HEADINGS] + [
        (
            group_label(g),
            str(len(g.entries)),
            _age(g.oldest_at_capture.age if g.oldest_at_capture else None),
            _age(g.oldest_at_as_of.age if g.oldest_at_as_of else None),
            interval_range(g),
            _short_holders(g, g.oldest_at_as_of or g.oldest_at_capture),
        )
        for g in groups
    ]
    widths = [max(len(r[i]) for r in rows) for i in range(len(HEADINGS) - 1)]
    lines = []
    for r in rows:
        cells = [
            r[i].ljust(widths[i]) if i in LEFT else r[i].rjust(widths[i])
            for i in range(len(widths))
        ]
        lines.append(("  " + "  ".join(cells) + "  " + r[-1]).rstrip())
    return lines


def window_line(window: HistoryWindow | None) -> str:
    if window is None:
        return "stored history window: not set"
    if window.days is None or window.start is None:
        return (
            "stored history window: all stored snapshots calibrated up to as of "
            f"{_time(window.end)}"
        )
    return (
        f"stored history window: {_plural(window.days, 'day')} before as of "
        f"({_time(window.start)} to {_time(window.end)})"
    )


def _coverage_lines(c: HistoryCoverage) -> list[str]:
    if not c.snapshots_read:
        lines = [f"  no stored snapshot of {c.backend_name} in this window"]
    else:
        lines = [
            f"  {_plural(c.snapshots_read, 'snapshot')} of {c.backend_name} read, calibrated "
            f"{_time(c.earliest_calibrated_at)} to {_time(c.latest_calibrated_at)}",
            f"  median gap {_age(c.median_gap)}, largest gap {_age(c.largest_gap)}; {NOT_SEEN}",
        ]
    if c.snapshots_without_calibrated_at:
        lines.append(
            f"  {_plural(c.snapshots_without_calibrated_at, 'stored snapshot')} without "
            "calibrated_at, not read"
        )
    return lines


def _shows_interval(g: AgeGroup) -> bool:
    """Whether the summary table shows a stored interval for this group: at least one of its
    series has enough history."""
    return g.history is not None and g.history.series_with_enough_history > 0


def _history_lines(report: FootprintAgeReport) -> list[str]:
    if report.history_window is None:
        return []
    lines = [window_line(report.history_window)]
    if report.history_coverage is not None:
        lines += _coverage_lines(report.history_coverage)
    if report.history_window.days is None and any(_shows_interval(g) for g in report.groups):
        lines.append(WINDOW_HINT)
    return lines


def wrap(line: str) -> list[str]:
    """``line`` wrapped at ``WIDTH``, continuation lines indented two more spaces. Words,
    IDs and hyphenated names are never split."""
    if len(line) <= WIDTH:
        return [line.replace(NBSP, " ")]
    indent = line[: len(line) - len(line.lstrip(" "))]
    return [
        part.replace(NBSP, " ")
        for part in textwrap.wrap(
            line,
            width=WIDTH,
            subsequent_indent=indent + "  ",
            break_long_words=False,
            break_on_hyphens=False,
        )
    ]


def _excluded_label(entries: Sequence[ExcludedEntry]) -> str:
    """The operation when all entries share one, otherwise the parameter names."""
    operations = {e.operation for e in entries}
    if len(operations) == 1 and None not in operations:
        return str(operations.pop())
    if all(e.resource_kind == "unscoped" for e in entries):
        return "data not scoped to resources"
    return ", ".join(sorted({e.parameter or "data not scoped to resources" for e in entries}))


def excluded_line(excluded: Sequence[ExcludedEntry]) -> str:
    """One line: the total, then values that are not physical measurements (a named
    parameter excluded by the adapter's list) and calibration not read for a resource (a whole
    operation or unscoped data)."""
    by_reason: dict[tuple[str, str], list[ExcludedEntry]] = {}
    for e in excluded:
        by_reason.setdefault((e.reason, e.source), []).append(e)
    values = [v for v in by_reason.values() if v[0].parameter is not None]
    unread = [v for v in by_reason.values() if v[0].parameter is None]
    parts = []
    if values:
        labels = ", ".join(sorted(_excluded_label(v) for v in values))
        parts.append(f"{sum(map(len, values))} are not physical measurements ({labels})")
    if unread:
        labels = ", ".join(sorted(_excluded_label(v) for v in unread))
        parts.append(
            f"{sum(map(len, unread))} have no calibration read for a footprint resource ({labels})"
        )
    entries = _plural(len(excluded), "entry", "entries")
    return f"{entries} excluded, no age: {'; '.join(parts)}; see --verbose."


def _oldest_overall(report: FootprintAgeReport) -> list[str]:
    lines = []
    for o in report.oldest_overall:
        holders = ", ".join(resource_label(o.resource_kind, o.operation, r) for r in o.resources)
        lines.append(
            f"oldest overall: {o.operation or 'qubit'} {o.parameter} on {holders}, dated "
            f"{_time(o.measured_at)}: {_hours(o.age_at_capture)} at capture, "
            f"{_hours(o.age_at_as_of)} as of"
        )
    return lines


def render_ages_summary(report: FootprintAgeReport) -> str:
    """The default text. The table keeps its rows whole; every other line is wrapped at
    ``WIDTH`` columns."""
    lines = [part for line in _header(report) for part in wrap(line)]
    if report.groups:
        lines += ["", "Oldest age per parameter group (medians and interval series: --verbose):"]
        lines += _table(report.groups)
        rest = list(INTERVAL_NOTE)
    else:
        rest = []
    lines += [part for line in _rest(report, rest) for part in wrap(line)]
    return "\n".join(lines)


def _rest(report: FootprintAgeReport, lines: list[str]) -> list[str]:
    """The summary lines after the table."""
    if report.groups:
        gaps = [f"  {group_label(g)}: {'; '.join(_gaps(g))}" for g in report.groups if _gaps(g)]
        if gaps:
            lines += ["without an age or not reported:", *gaps]
    if report.unavailable_resources:
        names = ", ".join(_unavailable(u) for u in report.unavailable_resources)
        lines.append(f"resources with no calibration entry: {names}")
    if report.excluded:
        lines.append(excluded_line(report.excluded))
    lines += _history_lines(report)
    if report.status in (AgeReportStatus.COMPLETE, AgeReportStatus.PARTIAL):
        lines.append(AGE_NOTE)
    lines.append(FOOTER)
    return lines


def _unavailable(u: UnavailableResource) -> str:
    return resource_label(u.resource_kind, u.operation, u.qubits)


def _entry_line(g: AgeGroup, e: AgeEntry) -> str:
    capture = (
        _hours_and_seconds(e.age_at_capture)
        if e.age_at_capture
        else f"none ({e.age_at_capture_unavailable_reason})"
    )
    as_of = (
        _hours_and_seconds(e.age_at_as_of)
        if e.age_at_as_of
        else f"none ({e.age_at_as_of_unavailable_reason})"
    )
    return (
        f"    {resource_label(g.resource_kind, g.operation, e.qubits)}: {_value(e)}, dated "
        f"{_time(e.measured_at) if e.measured_at else 'no date'}; age at capture {capture}; "
        f"age as of {as_of}"
    )


def _series_line(g: AgeGroup, s: IntervalSeries) -> str:
    where = resource_label(g.resource_kind, g.operation, s.qubits)
    if s.not_enough_history:
        return f"      {where}: {s.not_enough_history}"
    return (
        f"      {where}: {s.distinct_dates} distinct dates in {s.snapshots_with_values} "
        f"snapshots, {_time(s.first_date)} to {_time(s.last_date)}; stored interval, upper "
        f"bound: min {_hours_and_seconds(s.interval_min)}, median "
        f"{_hours_and_seconds(s.interval_median)}, max {_hours_and_seconds(s.interval_max)}"
    )


def _group_history_lines(g: AgeGroup) -> list[str]:
    h = g.history
    if h is None:
        return ["    stored intervals: not read"]
    low, high = h.median_interval_min, h.median_interval_max
    median_range = (
        f"; range of series medians {_hours_and_seconds(low)} to {_hours_and_seconds(high)}"
        if low is not None and high is not None
        else ""
    )
    return [
        f"    stored intervals, upper bound on the provider's interval: "
        f"{h.series_with_enough_history} of {_plural(len(h.series), 'series', 'series')} with "
        f"at least {MINIMUM_DATES} dates{median_range}",
        *(_series_line(g, s) for s in h.series),
    ]


def _oldest_line(label: str, g: AgeGroup, oldest: OldestAge | None) -> str:
    if oldest is None:
        return f"    {label}: none"
    return (
        f"    {label}: {_hours_and_seconds(oldest.age)}, dated {_time(oldest.measured_at)}, "
        f"held by {_holders(g, oldest)}"
    )


def _run_source_lines(src: FootprintRunSource) -> list[str]:
    mapping = src.device_mapping
    return [
        f"footprint source: run {src.run_id} on {src.backend_name or 'no backend'} "
        f"(calibration source {src.snapshot_source.value if src.snapshot_source else 'none'}, "
        f"calibrated {_time(src.calibrated_at) if src.calibrated_at else 'unknown'}, recorded "
        f"device {src.recorded_device or 'none'})",
        f"device mapping: {mapping.fake} -> {mapping.device} [{mapping.source}]"
        if mapping
        else "device mapping: none",
    ]


def _compilation_source_lines(src: FootprintCompilationSource) -> list[str]:
    w, config, t = src.workload, src.compile_config, src.transpiled
    options = ", ".join(f"{k}={v}" for k, v in sorted(src.target.options.items()))
    packages = ", ".join(f"{k} {v or 'not installed'}" for k, v in sorted(src.packages.items()))
    lines = [
        f"footprint source: pre-flight compilation ({src.method_version}) for "
        f"{src.backend_name}, nothing executed",
        f"  workload {w.source_path}, entrypoint {w.entrypoint}, name {w.name}, sha256 "
        f"{w.source_sha256}",
        f"  transpiler seed {config.seed_transpiler} ({src.seed_transpiler_source}), "
        f"optimization level {config.optimization_level}; packages: {packages}",
        f"  target: {src.target.builder} ({options})",
    ]
    lines += [f"  not applied: {stage}" for stage in src.target.stages_not_applied]
    if t is None:
        lines.append("  transpiled: not compiled")
    else:
        ops = ", ".join(f"{k} {v}" for k, v in sorted(t.op_counts.items()))
        lines.append(
            f"  transpiled with {t.compiler.name} {t.compiler.version}: depth {t.depth}, "
            f"{_plural(t.two_qubit_gate_count, 'two-qubit gate')}, operations {ops}"
        )
        lines.append(
            f"  OpenQASM 3 sha256 {t.qasm3_sha256}"
            if t.qasm3_sha256
            else f"  OpenQASM 3 export error: {t.qasm3_error}"
        )
    return lines


def render_ages(report: FootprintAgeReport) -> str:
    """The full text printed after the summary with ``--verbose``."""
    s, src = report.snapshot, report.footprint_source
    lines = [
        f"Calibration ages report {report.age_report_id} ({report.method_version})",
        f"snapshot: {s.snapshot_id}, provider {s.provider}, backend {s.backend_name} "
        f"{s.backend_version or ''}".rstrip()
        + f", source {s.source.value}, content hash {s.content_hash}",
        f"  calibrated {_time(s.calibrated_at)}, first stored {_time(s.captured_at)}, first live "
        f"capture {_first_live(report)}",
        *(
            _run_source_lines(src)
            if isinstance(src, FootprintRunSource)
            else _compilation_source_lines(src)
        ),
        f"presence checked: {'yes' if report.presence_checked else 'no'}",
    ]
    if report.missing_resources:
        lines.append(f"missing from the snapshot's device: {', '.join(report.missing_resources)}")
    fp = report.footprint
    lines.append(
        f"footprint ({fp.method} v{fp.method_version}): {fp.status.value}"
        + (f", {fp.reason}" if fp.reason else "")
    )
    if fp.operations:
        ops = ", ".join(
            f"{resource_label('operation', o.name, o.qubits)} x{o.count}" for o in fp.operations
        )
        lines.append(f"  operations: {ops}")
    lines.append("")
    lines.append("Entries per parameter group:")
    if not report.groups:
        lines.append("  none")
    for g in report.groups:
        lines.append(
            f"  {group_label(g)} [{g.unit or 'no unit'}]: "
            f"{_plural(g.footprint_resources, 'footprint resource')}, "
            f"{g.with_age_at_capture} with an age at capture, {g.with_age_at_as_of} with an age "
            "as of"
        )
        lines += [_entry_line(g, e) for e in g.entries]
        if g.not_reported:
            holders = ", ".join(
                resource_label(g.resource_kind, g.operation, r) for r in g.not_reported
            )
            lines.append(f"    not reported by: {holders}")
        lines.append(_oldest_line("oldest at capture", g, g.oldest_at_capture))
        lines.append(_oldest_line("oldest as of", g, g.oldest_at_as_of))
        lines.append(
            f"    median at capture: {_hours_and_seconds(g.median_at_capture)}; median as of: "
            f"{_hours_and_seconds(g.median_at_as_of)}"
        )
        lines += _group_history_lines(g)
    lines += ["", "Oldest overall (every resource):"]
    lines += [f"  {line.removeprefix('oldest overall: ')}" for line in _oldest_overall(report)]
    if not report.oldest_overall:
        lines.append("  none")
    lines += ["", "Excluded, no age:"]
    if not report.excluded:
        lines.append("  none")
    for e in report.excluded:
        what = resource_label(e.resource_kind, e.operation, e.qubits)
        lines.append(f"  {what} {e.parameter or '(all parameters)'}: {e.reason} [{e.source}]")
    lines += ["", "Resources with no calibration entry:"]
    if not report.unavailable_resources:
        lines.append("  none")
    for u in report.unavailable_resources:
        lines.append(f"  {_unavailable(u)}: {u.note or 'no note'}")
    lines += ["", "Stored history:", f"  {window_line(report.history_window)}"]
    c = report.history_coverage
    if c is None:
        lines.append("  not read: the report has no parameter group")
    else:
        lines += [f"  {line}" for line in _coverage_lines(c)]
        lines += [
            f"  provider {c.provider}; snapshot set {c.history_snapshot_set}",
            f"  minimum distinct dates per series: {c.minimum_dates}",
        ]
    lines += ["", "Limitations:"]
    lines += [f"  - {line}" for line in report.limitations]
    return "\n".join(lines)
