"""Human-readable rendering of a FootprintAgeReport (ADR 0011, section 6).

The summary prints ages in hours with one decimal; ``--verbose`` adds every entry, with
seconds as in the JSON. Every age line carries its unit.
"""

from collections.abc import Sequence
from datetime import datetime

from qivot.domain.ages import (
    AgeEntry,
    AgeGroup,
    AgeReportStatus,
    ExcludedEntry,
    FootprintAgeReport,
    OldestAge,
    UnavailableResource,
)
from qivot.domain.comparison import ResourceKind
from qivot.domain.metric import Metric

FOOTER = "Full detail: rerun with --verbose. Machine-readable: --json."
HEADINGS = (
    "group",
    "n",
    "oldest at capture",
    "oldest as of",
    "median at capture",
    "median as of",
    "oldest held by",
)


def _time(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%SZ") if value else "unknown"


def _hours(m: Metric | None) -> str:
    return "none" if m is None else f"{m.value / 3600:.1f} h"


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


def _gaps(g: AgeGroup) -> list[str]:
    found = []
    if g.not_reported:
        holders = ", ".join(resource_label(g.resource_kind, g.operation, r) for r in g.not_reported)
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
    ops = ", ".join(f"{name} {n}" for name, n in sorted(counts.items()))
    qubits = ", ".join(str(q) for q in fp.qubits)
    return (
        f"footprint: {_plural(len(fp.qubits), 'qubit')} ({qubits}); "
        f"{_plural(len(fp.operations), 'operation')} on distinct qubits ({ops})"
    )


def _first_live(report: FootprintAgeReport) -> str:
    first = report.snapshot.first_live_capture_at
    return _time(first) if first else "none"


def _header(report: FootprintAgeReport) -> list[str]:
    s, src = report.snapshot, report.footprint_source
    lines = [
        f"Calibration ages for the footprint of run {src.run_id} "
        f"({src.backend_name or 'no backend'})",
        f"snapshot {s.snapshot_id}: {s.backend_name} {s.backend_version or ''}".rstrip()
        + f", calibrated {_time(s.calibrated_at)}",
        f"  first live capture {_first_live(report)} "
        f"({_plural(s.live_captures, 'live capture')}, {_plural(s.lookup_captures, 'lookup')})",
        f"as of {_time(report.as_of)} ({report.as_of_source}); capture to as-of "
        f"{_hours(report.capture_to_as_of)}",
        f"status: {report.status.value}",
    ]
    if report.reason:
        lines.append(f"reason: {report.reason}")
    if report.age_at_capture_unavailable_reason:
        lines.append(f"ages at capture: {report.age_at_capture_unavailable_reason}")
    lines += [f"note: {n}" for n in report.notes]
    lines.append(_footprint_line(report))
    return lines


def _table(groups: Sequence[AgeGroup]) -> list[str]:
    rows = [HEADINGS] + [
        (
            group_label(g),
            str(len(g.entries)),
            _hours(g.oldest_at_capture.age if g.oldest_at_capture else None),
            _hours(g.oldest_at_as_of.age if g.oldest_at_as_of else None),
            _hours(g.median_at_capture),
            _hours(g.median_at_as_of),
            _holders(g, g.oldest_at_as_of or g.oldest_at_capture),
        )
        for g in groups
    ]
    widths = [max(len(r[i]) for r in rows) for i in range(len(HEADINGS) - 1)]
    lines = []
    for r in rows:
        cells = [r[0].ljust(widths[0])] + [r[i].rjust(widths[i]) for i in range(1, len(widths))]
        lines.append(("  " + "  ".join(cells) + "  " + r[-1]).rstrip())
    return lines


def _excluded_summary(excluded: Sequence[ExcludedEntry]) -> list[str]:
    by_reason: dict[tuple[str, str], list[ExcludedEntry]] = {}
    for e in excluded:
        by_reason.setdefault((e.reason, e.source), []).append(e)
    lines = []
    for (reason, source), entries in sorted(by_reason.items()):
        names = sorted(
            {
                f"{e.operation} {e.parameter}"
                if e.operation and e.parameter
                else e.parameter or e.operation or "data not scoped to resources"
                for e in entries
            }
        )
        lines.append(f"  {len(entries)} ({', '.join(names)}): {reason} [{source}]")
    return lines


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
    lines = _header(report)
    if report.groups:
        lines += ["", "Ages per parameter group (oldest and median over the footprint):"]
        lines += _table(report.groups)
        gaps = [f"  {group_label(g)}: {'; '.join(_gaps(g))}" for g in report.groups if _gaps(g)]
        if gaps:
            lines += ["without an age or not reported:", *gaps]
        lines += _oldest_overall(report)
    if report.unavailable_resources:
        names = ", ".join(_unavailable(u) for u in report.unavailable_resources)
        lines.append(f"resources with no calibration entry: {names}")
    if report.excluded:
        lines += ["excluded, no age (count, parameter names, reason, list):"]
        lines += _excluded_summary(report.excluded)
    if report.status in (AgeReportStatus.COMPLETE, AgeReportStatus.PARTIAL):
        lines.append(report.limitations[1])
    lines.append(FOOTER)
    return "\n".join(lines)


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


def _oldest_line(label: str, g: AgeGroup, oldest: OldestAge | None) -> str:
    if oldest is None:
        return f"    {label}: none"
    return (
        f"    {label}: {_hours_and_seconds(oldest.age)}, dated {_time(oldest.measured_at)}, "
        f"held by {_holders(g, oldest)}"
    )


def render_ages(report: FootprintAgeReport) -> str:
    """The full text printed after the summary with ``--verbose``."""
    s, src = report.snapshot, report.footprint_source
    mapping = src.device_mapping
    lines = [
        f"Calibration ages report {report.age_report_id} ({report.method_version})",
        f"snapshot: {s.snapshot_id}, provider {s.provider}, backend {s.backend_name} "
        f"{s.backend_version or ''}".rstrip()
        + f", source {s.source.value}, content hash {s.content_hash}",
        f"  calibrated {_time(s.calibrated_at)}, first stored {_time(s.captured_at)}, first live "
        f"capture {_first_live(report)}",
        f"footprint source: run {src.run_id} on {src.backend_name or 'no backend'} "
        f"(calibration source {src.snapshot_source.value if src.snapshot_source else 'none'}, "
        f"calibrated {_time(src.calibrated_at) if src.calibrated_at else 'unknown'}, recorded "
        f"device {src.recorded_device or 'none'})",
        f"device mapping: {mapping.fake} -> {mapping.device} [{mapping.source}]"
        if mapping
        else "device mapping: none",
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
    lines += ["", "Limitations:"]
    lines += [f"  - {line}" for line in report.limitations]
    return "\n".join(lines)
