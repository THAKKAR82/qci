"""Human-readable rendering of a CheckReport (ADR 0013, section h).

The first three lines give the count and the names of each outcome, for every exit code.
Each check then prints its outcome, its condition in the file's terms, the footprint and the
snapshot it used, and the resources beyond the limit or without a usable value. ``--verbose``
adds every matching resource and the limitations.
"""

from collections.abc import Sequence

from qivot.cli.render_ages import NBSP, wrap
from qivot.compare.checks import duration, number, resource_label, stamp, unit_label
from qivot.domain.checks import (
    CheckFootprint,
    CheckOutcome,
    CheckReport,
    CheckResult,
    CheckSnapshot,
    OutcomeCount,
    ReportedExtreme,
    ResourceReading,
)
from qivot.domain.comparison import ResourceKind

OUTCOME_TEXT = {
    CheckOutcome.MET: "condition met",
    CheckOutcome.NOT_MET: "condition not met",
    CheckOutcome.NOT_EVALUATED: "could not be evaluated",
}
SHOWN = 12
"""Resources listed in the default text before "and N more"; --verbose lists every one."""
FOOTER = "This outcome is not stored. Full detail and limitations: --verbose or --json."


def _count_line(count: OutcomeCount, label: str) -> str:
    names = f": {', '.join(count.checks)}" if count.checks else ""
    return f"{count.count} {label}{names}"


def summary_lines(report: CheckReport) -> list[str]:
    s = report.summary
    return [
        _count_line(s.met, "met"),
        _count_line(s.not_met, "not met"),
        _count_line(s.not_evaluated, "could not be evaluated"),
    ]


def _short_hash(value: str) -> str:
    prefix, _, digest = value.partition(":")
    return f"{prefix}:{digest[:4]}…{digest[-4:]}" if len(digest) > 8 else value


def _header(report: CheckReport) -> list[str]:
    f = report.file
    return [
        f"Checks in {f.path} ({f.file_schema}, file {_short_hash(f.sha256)})",
        f"As of {stamp(report.as_of)} ({report.as_of_source})",
    ]


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _footprint_line(fp: CheckFootprint, verbose: bool) -> str:
    counts: dict[str, int] = {}
    for op in fp.operations:
        counts[op.name] = counts.get(op.name, 0) + 1
    if verbose:
        ops = ", ".join(
            resource_label(ResourceKind.OPERATION, o.name, o.qubits) for o in fp.operations
        )
    else:
        ops = ", ".join(f"{name}{NBSP}{n}" for name, n in sorted(counts.items()))
    qubits = ", ".join(str(q) for q in fp.qubits)
    backend = f", backend {fp.backend_name}" if fp.backend_name else ", no backend recorded"
    if fp.mapped_device:
        backend += f", mapped to {fp.mapped_device} ({fp.mapping_source})"
    return (
        f"  Footprint of run {fp.run_id}{backend}: {_plural(len(fp.qubits), 'qubit')} "
        f"({qubits}); {_plural(len(fp.operations), 'operation')} on distinct qubits ({ops})"
    )


def _capped(items: Sequence[str], verbose: bool, sep: str = " ") -> str:
    """Every item with --verbose; otherwise the first ``SHOWN``, and how many more."""
    if verbose or len(items) <= SHOWN:
        return sep.join(items)
    more = len(items) - SHOWN
    return f"{sep.join(items[:SHOWN])}, and {more} more (--verbose lists every one)"


def _watched_line(c: CheckResult, verbose: bool) -> str:
    if c.operation is None:
        qubits = _capped([str(q[0]) for q in c.watched_resources], verbose, ", ")
        return f"  Watched: {c.parameter} of qubits {qubits}"
    pairs = _capped(["(" + ",".join(map(str, q)) + ")" for q in c.watched_resources], verbose)
    return f"  Watched: {c.parameter} of {c.operation} on {pairs}"


def _holders(c: CheckResult, e: ReportedExtreme, verbose: bool) -> str:
    kind = ResourceKind.QUBIT if c.operation is None else ResourceKind.OPERATION
    return _capped([resource_label(kind, c.operation, q) for q in e.resources], verbose, ", ")


def _extreme_line(c: CheckResult, verbose: bool) -> str | None:
    e = c.extreme
    if e is None:
        return None
    what = "age" if e.which == "oldest_age" else "value"
    label = {"largest_value": "Largest", "smallest_value": "Smallest", "oldest_age": "Oldest"}[
        e.which
    ]
    if e.covers == "all_matching_resources":
        head = f"{label} {what}"
    else:
        head = (
            f"{label} usable {what} (over the {e.resources_covered} of "
            f"{c.matching_resources} matching resources with a usable {what})"
        )
    if e.age_at_as_of is not None and e.measured_at is not None:
        figure = f"{_nb(duration(e.age_at_as_of.value))}, dated {stamp(e.measured_at)}"
    else:
        figure = f"{number(e.value or 0.0)} {unit_label(e.unit)}"
    return f"  {head}: {figure}, at {_holders(c, e, verbose)}"


def _snapshot_line(s: CheckSnapshot) -> str:
    limit = "no limit" if s.max_age_hours == "no_limit" else f"limit {s.max_age_hours} h"
    age = _nb(duration(s.capture_to_as_of.value))
    return (
        f"  Snapshot {s.snapshot_id} of {s.backend_name}: newest live capture "
        f"{stamp(s.newest_live_capture_at)}, {age} before as of ({limit})"
    )


def _nb(text: str) -> str:
    """Keeps a duration on one line when wrapping."""
    return text.replace(" ", NBSP)


def _label(r: ResourceReading) -> str:
    return resource_label(r.resource_kind, r.operation, r.qubits)


def _value(r: ResourceReading) -> str:
    if r.value is None:
        return "no value"
    if isinstance(r.value, str):
        return f"text {r.value!r}"
    return f"{number(r.value)} {unit_label(r.unit)}"


def _age(r: ResourceReading) -> str:
    if r.age_at_as_of is None or r.measured_at is None:
        return "no age at as of"
    return f"dated {stamp(r.measured_at)}, {_nb(duration(r.age_at_as_of.value))} before as of"


def _beyond_word(c: CheckResult) -> str:
    if c.kind == "calibration_age":
        return f"dated more than {c.older_than_hours} h before as of"
    side = "above" if c.when == "any_above" else "below"
    return f"{side} {number(c.limit or 0.0)}"


def _within_word(c: CheckResult) -> str:
    if c.kind == "calibration_age":
        return f"dated at most {c.older_than_hours} h before as of"
    side = "above" if c.when == "any_above" else "below"
    return f"not {side} {number(c.limit or 0.0)}"


def _brief(c: CheckResult, r: ResourceReading) -> str:
    return (
        f"{_label(r)} {_value(r)}"
        if c.kind == "calibration_value"
        else (f"{_label(r)} ({_age(r)})")
    )


def _reading_line(c: CheckResult, r: ResourceReading) -> str:
    if r.beyond_limit is None:
        state = f"no usable {'value' if c.kind == 'calibration_value' else 'age'}: "
        state += str(r.unusable_reason)
    else:
        state = _beyond_word(c) if r.beyond_limit else _within_word(c)
    return f"    {_label(r)}: {_value(r)}; {_age(r)}; {state}"


def _check_lines(c: CheckResult, verbose: bool) -> list[str]:
    lines = [f"{c.name}: {OUTCOME_TEXT[c.outcome]}", f"  Condition: {c.condition}"]
    if c.footprint is not None:
        lines.append(_footprint_line(c.footprint, verbose))
    if c.watched_resources:
        lines.append(_watched_line(c, verbose))
    if c.snapshot is not None:
        lines.append(_snapshot_line(c.snapshot))
    for reason in c.reasons:
        lines.append(f"  Reason: {reason}")
    if c.available:
        lines.append("  Available for this footprint:")
        lines += [f"    {a}" for a in c.available]
    if c.readings:
        lines.append(
            f"  Matching resources: {c.matching_resources}; {_beyond_word(c)}: {c.beyond_limit}; "
            f"{_within_word(c)}: {c.within_limit}; not usable: {c.without_usable}"
        )
        extreme = _extreme_line(c, verbose)
        if extreme is not None:
            lines.append(extreme)
        if verbose:
            lines.append("  Every matching resource:")
            lines += [_reading_line(c, r) for r in c.readings]
        else:
            beyond = [r for r in c.readings if r.beyond_limit]
            unusable = [r for r in c.readings if r.beyond_limit is None]
            if len(beyond) > 1:
                lines.append(f"  {_beyond_word(c).capitalize()}:")
                lines += _capped_lines([f"    {_brief(c, r)}" for r in beyond])
            if unusable:
                lines.append("  Without a usable value or age:")
                lines += _capped_lines([f"    {_label(r)}: {r.unusable_reason}" for r in unusable])
    if verbose:
        lines += [f"  Note: {note}" for note in c.notes]
    return lines


def _capped_lines(lines: list[str]) -> list[str]:
    if len(lines) <= SHOWN:
        return lines
    return [*lines[:SHOWN], f"    and {len(lines) - SHOWN} more (--verbose lists every one)"]


def _wrapped(lines: Sequence[str]) -> list[str]:
    return [part for line in lines for part in wrap(line)]


def render_check(report: CheckReport, *, verbose: bool = False) -> str:
    lines = summary_lines(report) + _header(report)
    for c in report.checks:
        lines += ["", *_check_lines(c, verbose)]
    lines.append("")
    if verbose:
        lines.append("Limitations:")
        lines += [f"  - {text}" for text in report.limitations]
    else:
        lines.append(FOOTER)
    return "\n".join(_wrapped(lines))
