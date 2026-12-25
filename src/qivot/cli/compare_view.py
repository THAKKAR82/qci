"""Semantic, side-by-side rows for the interactive run comparison."""

import textwrap
from dataclasses import dataclass
from difflib import SequenceMatcher
from re import finditer

from qivot.domain.comparison import (
    CircuitStructureComparison,
    Comparison,
    CounterComparison,
    MappingComparison,
    SetComparison,
    ValueComparison,
)
from qivot.domain.metric import Metric


@dataclass(frozen=True)
class CompareRow:
    label: str
    baseline: str
    candidate: str
    changed: bool = False
    section: bool = False
    note: bool = False
    """A full-width note: ``label`` is the text; both columns are unused."""


LONG_LIST = 10
"""Sets with more entries are summarized: a count when unchanged, only the differences when not."""


def _display(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, list | tuple):
        return ", ".join(_display(part) for part in value) or "(empty)"
    if isinstance(value, dict):
        return (
            ", ".join(f"{key}: {_display(item)}" for key, item in sorted(value.items()))
            or "(empty)"
        )
    return str(value)


def _metric(metric: Metric, spec: str) -> str:
    return f"{metric.value:{spec}} ({metric.kind.value})"


def _entry(value: object) -> str:
    return f"[{_display(value)}]" if isinstance(value, list | tuple) else _display(value)


def comparison_rows(comparison: Comparison) -> list[CompareRow]:
    """Select normalized comparison fields; provider payloads are never traversed."""
    rows: list[CompareRow] = []

    def section(name: str, status: object, note: str | None = None) -> None:
        rows.append(CompareRow(f"{name}  [{_display(status)}]", note or "", "", section=True))

    def value(name: str, item: ValueComparison | None) -> None:
        if item is not None:
            rows.append(
                CompareRow(
                    name,
                    _display(item.baseline),
                    _display(item.candidate),
                    item.status == "changed",
                )
            )

    def values(owner: object, names: tuple[str, ...]) -> None:
        for name in names:
            value(name.replace("_", " "), getattr(owner, name))

    def sets(name: str, item: SetComparison | None) -> None:
        if item is None:
            return
        size = max(
            len(item.common) + len(item.baseline_only), len(item.common) + len(item.candidate_only)
        )
        if size > LONG_LIST:
            common = f"{len(item.common)} common"
            if item.status != "changed":
                count = f"{len(item.common)} entries"
                rows.append(CompareRow(name, count, count))
                return
            only_baseline = ", ".join(_entry(value) for value in item.baseline_only) or "none"
            only_candidate = ", ".join(_entry(value) for value in item.candidate_only) or "none"
            rows.append(
                CompareRow(
                    name,
                    f"only in baseline: {only_baseline}; {common}",
                    f"only in candidate: {only_candidate}; {common}",
                    True,
                )
            )
        else:
            rows.append(
                CompareRow(
                    name,
                    _display([*item.common, *item.baseline_only]),
                    _display([*item.common, *item.candidate_only]),
                    item.status == "changed",
                )
            )

    def mapping(name: str, item: MappingComparison) -> None:
        for change in item.changed:
            rows.append(
                CompareRow(
                    f"{name} · {change.key}",
                    _display(change.baseline),
                    _display(change.candidate),
                    True,
                )
            )
        for key in item.baseline_only:
            rows.append(CompareRow(f"{name} · {key}", "present", "—", True))
        for key in item.candidate_only:
            rows.append(CompareRow(f"{name} · {key}", "—", "present", True))
        if item.status == "unchanged":
            rows.append(CompareRow(name, "same package versions", "same package versions"))

    def counters(name: str, item: CounterComparison) -> None:
        for change in item.changed:
            rows.append(
                CompareRow(
                    f"{name} · {change.key}", str(change.baseline), str(change.candidate), True
                )
            )

    def structure(item: CircuitStructureComparison) -> None:
        values(
            item,
            (
                "num_qubits",
                "num_clbits",
                "depth",
                "size",
                "two_qubit_gate_count",
                "qasm3_sha256",
                "qasm3_exporter",
            ),
        )
        counters("operation count", item.op_counts)

    source = comparison.source
    section("Source", source.status.value)
    values(
        source,
        (
            "workload_name",
            "source_path",
            "source_sha256",
            "entrypoint",
            "git_commit",
            "git_branch",
            "git_dirty",
            "git_remote",
        ),
    )

    environment = comparison.environment
    section("Environment", environment.status.value)
    values(environment, ("python_version", "python_implementation", "platform", "environment_hash"))
    mapping("package", environment.packages)

    logical = comparison.logical_circuit
    section("Logical circuit", logical.status.value)
    structure(logical.structure)
    sets("two qubit edges", logical.two_qubit_edges)

    compilation = comparison.compilation
    section("Compilation", compilation.status.value, compilation.note)
    values(
        compilation,
        ("compiler", "optimization_level", "seed_transpiler", "initial_layout", "final_layout"),
    )
    if compilation.transpiled is not None:
        section("Transpiled circuit", compilation.status.value)
        structure(compilation.transpiled)

    execution = comparison.execution
    section("Execution", execution.status.value, execution.note)
    values(execution, ("shots", "seed_simulator", "primitive"))

    backend = comparison.backend
    section("Backend", backend.status.value, backend.note)
    values(
        backend,
        (
            "provider",
            "name",
            "version",
            "num_qubits",
            "is_simulator",
            "snapshot_source",
            "calibrated_at",
        ),
    )
    sets("basis gates", backend.basis_gates)
    sets("coupling edges", backend.coupling_edges)

    footprint = comparison.footprint
    section("Physical footprint", footprint.status.value, footprint.reason)
    rows.append(
        CompareRow(
            "footprint status",
            comparison.baseline_footprint.status.value,
            comparison.candidate_footprint.status.value,
        )
    )
    sets("physical qubits", footprint.qubits)
    sets("measured qubits", footprint.measured_qubits)
    for op in footprint.baseline_only_operations:
        rows.append(CompareRow(f"operation · {op.name}{list(op.qubits)}", "present", "—", True))
    for op in footprint.candidate_only_operations:
        rows.append(CompareRow(f"operation · {op.name}{list(op.qubits)}", "—", "present", True))
    for change in footprint.operation_count_changes:
        rows.append(
            CompareRow(
                f"operation · {change.name}{list(change.qubits)}",
                str(change.baseline),
                str(change.candidate),
                True,
            )
        )
    values(footprint, ("initial_layout", "final_layout"))

    hardware = comparison.hardware
    section("Hardware on shared resources", hardware.status.value, hardware.reason)
    rows.append(
        CompareRow(
            "global snapshot differs",
            "",
            _display(hardware.global_snapshot_changed),
            hardware.global_snapshot_changed is True,
        )
    )
    rows.append(
        CompareRow(
            "snapshot source",
            _display(hardware.baseline_snapshot_source),
            _display(hardware.candidate_snapshot_source),
            hardware.baseline_snapshot_source != hardware.candidate_snapshot_source,
        )
    )
    for parameter in hardware.shared_resource_parameters:
        resource = (
            f"{parameter.resource_kind.value} {parameter.operation or ''}{list(parameter.qubits)}"
        )
        label = f"{resource} · {parameter.parameter}"
        unit = f" {parameter.unit}" if parameter.unit else ""
        rows.append(
            CompareRow(
                label,
                f"{_display(parameter.baseline)}{unit}",
                f"{_display(parameter.candidate)}{unit}",
                parameter.status == "changed",
            )
        )
    for item in hardware.unavailable:
        rows.append(CompareRow("unavailable", item, item))
    for item in hardware.excluded:
        rows.append(CompareRow("excluded", item, item))

    distribution = comparison.distribution
    section("Observed distribution", distribution.status.value)
    rows.append(
        CompareRow(
            "counts",
            _display(comparison.baseline_counts),
            _display(comparison.candidate_counts),
            comparison.baseline_counts != comparison.candidate_counts,
        )
    )
    rows.append(
        CompareRow(
            "shots",
            _display(distribution.baseline_shots),
            _display(distribution.candidate_shots),
            distribution.baseline_shots != distribution.candidate_shots,
        )
    )
    for metric in (distribution.tvd, distribution.hellinger_distance):
        if metric is not None:
            rows.append(CompareRow(metric.name, "", _metric(metric, ".6g")))
    if distribution.sampling_floor is not None:
        floor = distribution.sampling_floor
        rows.append(CompareRow("TVD sampling floor p50", "", _metric(floor.null_p50, ".6g")))
        rows.append(CompareRow("TVD sampling floor p95", "", _metric(floor.null_p95, ".6g")))
        rows.append(CompareRow("TVD sampling floor p99", "", _metric(floor.null_p99, ".6g")))
        rows.append(CompareRow("Monte Carlo p", "", _metric(floor.p_value, ".6g")))
    if distribution.sampling_floor_unavailable_reason:
        rows.append(
            CompareRow(
                "sampling floor unavailable",
                distribution.sampling_floor_unavailable_reason,
                distribution.sampling_floor_unavailable_reason,
            )
        )
    for reason in distribution.reasons:
        rows.append(CompareRow("note", reason, reason))
    if distribution.status.value == "changed":
        rows.append(
            CompareRow(
                "note",
                "Observed samples differ; this does not establish a change in the "
                "underlying distribution.",
                "",
            )
        )

    for observable in comparison.observables:
        section(f"Observable · {observable.spec.name}", observable.status.value)
        if observable.baseline is not None and observable.candidate is not None:
            base, cand = observable.baseline, observable.candidate
            rows.append(
                CompareRow(
                    "observed estimate",
                    f"{base.k}/{base.n} = {_metric(base.estimate, '.4f')}",
                    f"{cand.k}/{cand.n} = {_metric(cand.estimate, '.4f')}",
                    observable.status.value == "changed",
                )
            )
            rows.append(
                CompareRow(
                    "Wilson 95% interval",
                    f"{_metric(base.wilson_lower, '.4f')} to {_metric(base.wilson_upper, '.4f')}",
                    f"{_metric(cand.wilson_lower, '.4f')} to {_metric(cand.wilson_upper, '.4f')}",
                )
            )
        difference = observable.difference
        if difference is not None:
            rows.append(
                CompareRow(
                    "estimate delta (candidate - baseline)",
                    "",
                    _metric(difference.delta, "+.4f"),
                )
            )
            if difference.newcombe_lower is not None and difference.newcombe_upper is not None:
                rows.append(
                    CompareRow(
                        "Newcombe 95% interval of the delta",
                        "",
                        f"{_metric(difference.newcombe_lower, '+.4f')} to "
                        f"{_metric(difference.newcombe_upper, '+.4f')}",
                    )
                )
        if observable.difference_unavailable_reason:
            rows.append(CompareRow(observable.difference_unavailable_reason, "", "", note=True))
        for reason in observable.reasons:
            rows.append(CompareRow("note", reason, reason))

    section("Limitations", len(comparison.limitations))
    for limitation in comparison.limitations:
        rows.append(CompareRow(limitation, "", "", note=True))
    return rows


def _note_lines(text: str, width: int) -> list[str]:
    return textwrap.wrap(
        text, width, initial_indent="  - ", subsequent_indent="    ", break_on_hyphens=False
    ) or [""]


def format_rows(
    rows: list[CompareRow], width: int, baseline_id: str, candidate_id: str
) -> tuple[list[str], list[bool]]:
    """Lay out two aligned columns within a bordered panel's inner width."""
    content_width = max(24, width)
    column_width = max(10, (content_width - 3) // 2)
    baseline_header = f"BASELINE {baseline_id[: column_width - 9]}"
    candidate_header = f"CANDIDATE {candidate_id[: column_width - 10]}"
    result = [
        f"{baseline_header:<{column_width}} │ {candidate_header}",
        "─" * column_width + "─┼─" + "─" * column_width,
    ]
    marks = [False, False]
    for row in rows:
        if row.note:
            parts = _note_lines(row.label, content_width)
            result.extend(parts)
            marks.extend([False] * len(parts))
            continue
        if row.section:
            result.append(f"  {row.label}")
            marks.append(False)
            if row.baseline:
                result.extend(textwrap.wrap(row.baseline, content_width - 2) or [""])
                marks.extend([False] * len(textwrap.wrap(row.baseline, content_width - 2) or [""]))
            continue
        prefix = "* " if row.changed else "  "
        left = f"{prefix}{row.label}: {row.baseline}"
        right = f"{prefix}{row.label}: {row.candidate}"
        left_parts = textwrap.wrap(
            left, column_width, break_long_words=True, break_on_hyphens=False
        ) or [""]
        right_parts = textwrap.wrap(
            right, column_width, break_long_words=True, break_on_hyphens=False
        ) or [""]
        for index in range(max(len(left_parts), len(right_parts))):
            lpart = left_parts[index] if index < len(left_parts) else ""
            rpart = right_parts[index] if index < len(right_parts) else ""
            result.append(f"{lpart:<{column_width}} │ {rpart}")
            marks.append(row.changed)
    return result, marks


def difference_spans(
    rows: list[CompareRow], width: int, baseline_id: str, candidate_id: str
) -> tuple[list[str], list[list[tuple[int, int, str]]]]:
    """Lay out rows with character ranges for values that differ."""
    content_width = max(24, width)
    column_width = max(10, (content_width - 3) // 2)
    baseline_header = f"BASELINE {baseline_id[: column_width - 9]}"
    candidate_header = f"CANDIDATE {candidate_id[: column_width - 10]}"
    lines = [
        f"{baseline_header:<{column_width}} │ {candidate_header}",
        "─" * column_width + "─┼─" + "─" * column_width,
    ]
    spans: list[list[tuple[int, int, str]]] = [[], []]
    for row in rows:
        if row.note:
            for part in _note_lines(row.label, content_width):
                lines.append(part)
                spans.append([])
            continue
        if row.section:
            lines.append(f"  {row.label}")
            spans.append([])
            if row.baseline:
                for part in textwrap.wrap(row.baseline, content_width - 2) or [""]:
                    lines.append(part)
                    spans.append([])
            continue

        prefix = "* " if row.changed else "  "
        left_label = f"{prefix}{row.label}: "
        right_label = f"{prefix}{row.label}: "
        left = left_label + row.baseline
        right = right_label + row.candidate
        left_marks = [False] * len(left)
        right_marks = [False] * len(right)
        if row.changed:
            baseline_tokens = list(finditer(r"\s+|\S+", row.baseline))
            candidate_tokens = list(finditer(r"\s+|\S+", row.candidate))
            matcher = SequenceMatcher(
                None,
                [token.group() for token in baseline_tokens],
                [token.group() for token in candidate_tokens],
                autojunk=False,
            )
            for tag, a1, a2, b1, b2 in matcher.get_opcodes():
                if tag != "equal":
                    if a1 < a2:
                        start = baseline_tokens[a1].start()
                        end = baseline_tokens[a2 - 1].end()
                        left_marks[len(left_label) + start : len(left_label) + end] = [True] * (
                            end - start
                        )
                    if b1 < b2:
                        start = candidate_tokens[b1].start()
                        end = candidate_tokens[b2 - 1].end()
                        right_marks[len(right_label) + start : len(right_label) + end] = [True] * (
                            end - start
                        )
        chunks = max(
            (len(left) + column_width - 1) // column_width,
            (len(right) + column_width - 1) // column_width,
        )
        for index in range(chunks):
            start = index * column_width
            left_part = left[start : start + column_width]
            right_part = right[start : start + column_width]
            line = f"{left_part:<{column_width}} │ {right_part}"
            active: list[tuple[int, int, str]] = []
            for marks, offset, side in (
                (left_marks[start : start + column_width], 0, "baseline"),
                (right_marks[start : start + column_width], column_width + 3, "candidate"),
            ):
                begin: int | None = None
                for position, marked in enumerate([*marks, False]):
                    if marked and begin is None:
                        begin = position
                    elif not marked and begin is not None:
                        active.append((offset + begin, offset + position, side))
                        begin = None
            lines.append(line)
            spans.append(active)
    return lines, spans
