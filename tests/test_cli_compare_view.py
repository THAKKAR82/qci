"""Interactive comparison layout and terminal mode transitions."""

from collections.abc import Iterator

import pytest
from pydantic import JsonValue

from conftest import physical_bell_qasm, physical_run
from qivot.cli.compare_view import CompareRow, comparison_rows, difference_spans, format_rows
from qivot.cli.interactive import InteractiveUI
from qivot.domain.comparison import Comparison, ObservableSpec, SetComparison
from qivot.services.compare_service import CompareService
from qivot.storage.sqlite import SqliteRunRepository


@pytest.fixture
def comparison(repo: SqliteRunRepository) -> object:
    repo.save(physical_run("BASE", qasm3=physical_bell_qasm(1, 0)))
    repo.save(
        physical_run(
            "CAND",
            qasm3=physical_bell_qasm(1, 0),
            counts={"c": {"00": 40, "11": 60}},
        )
    )
    return CompareService(repo, {}).compare("BASE", "CAND")


def test_semantic_rows_keep_direction_and_mark_differences(comparison: object) -> None:
    from qivot.domain.comparison import Comparison

    assert isinstance(comparison, Comparison)
    rows = comparison_rows(comparison)
    assert rows[0].section and rows[0].label.startswith("Source")
    assert any(row.label == "counts" and row.changed for row in rows)
    assert any(row.label == "snapshot source" for row in rows)
    lines, marks = format_rows(rows, 84, "BASE", "CAND")
    assert "BASELINE BASE" in lines[0]
    assert "CANDIDATE CAND" in lines[0]
    assert any("* counts:" in line and mark for line, mark in zip(lines, marks, strict=True))


def test_compare_view_expands_returns_inline_and_preserves_scroll(comparison: object) -> None:
    from qivot.domain.comparison import Comparison

    assert isinstance(comparison, Comparison)
    screens: list[str] = []
    keys: Iterator[str] = iter(["PGDN", "f", "f", "BACKSPACE"])
    ui = InteractiveUI(key_reader=lambda: next(keys), writer=screens.append, height=20, width=110)

    ui.show_comparison(comparison)

    assert screens.count("\x1b[?1049h\x1b[H") == 1
    assert screens.count("\x1b[?1049l") == 1
    assert any("BASELINE BASE" in part for part in screens)
    assert any("CANDIDATE CAND" in part for part in screens)
    assert "f expand/shrink" in "".join(screens)


def test_compare_view_restores_terminal_after_input_error(comparison: object) -> None:
    from qivot.domain.comparison import Comparison

    assert isinstance(comparison, Comparison)
    screens: list[str] = []
    keys: Iterator[str] = iter(["f"])
    ui = InteractiveUI(key_reader=lambda: next(keys), writer=screens.append, height=20)

    with pytest.raises(StopIteration):
        ui.show_comparison(comparison)

    assert screens[-1] == "\x1b[?1049l"


def test_layout_wraps_both_columns_without_losing_the_change_marker() -> None:
    lines, marks = format_rows(
        [CompareRow("long field", "alpha beta gamma delta", "one two three four", True)],
        44,
        "BASE",
        "CAND",
    )
    assert all(len(line) <= 44 for line in lines)
    assert marks[2:]
    assert all(marks[2:])


def test_changed_text_highlights_whole_values_without_matching_incidental_characters() -> None:
    lines, spans = difference_spans(
        [CompareRow("seed", "alpha-123", "alpha-456", True)], 50, "BASE", "CAND"
    )
    row = lines[2]
    assert [(row[start:end], side) for start, end, side in spans[2]] == [
        ("alpha-123", "baseline"),
        ("alpha-456", "candidate"),
    ]
    screens: list[str] = []
    from qivot.cli.browser import InlinePanel

    InlinePanel(screens.append, height=12, width=80).draw(
        "Comparison", [row], "Backspace returns", highlight_spans=[spans[2]]
    )
    assert "\x1b[44;97malpha-123\x1b[0m" in screens[0]
    assert "\x1b[45;97malpha-456\x1b[0m" in screens[0]
    assert "\x1b[44;97mseed" not in screens[0]
    assert "\x1b[41" not in screens[0] and "\x1b[42" not in screens[0]


def test_hash_and_branch_changes_highlight_continuously_across_lines() -> None:
    baseline_hash = "26b57305c3b03ea44e9f6298e954acb88a276d5f"
    candidate_hash = "c507fae4153f8b90e733ba2a2b4032fd84374ecd"
    baseline_branch = "feat/interactive-run-browser"
    candidate_branch = "master"
    for label, baseline, candidate in (
        ("git commit", baseline_hash, candidate_hash),
        ("git branch", baseline_branch, candidate_branch),
    ):
        lines, spans = difference_spans(
            [CompareRow(label, baseline, candidate, True)], 44, "BASE", "CAND"
        )
        for side, expected in (("baseline", baseline), ("candidate", candidate)):
            highlighted = "".join(
                line[first:last]
                for line, line_spans in zip(lines[2:], spans[2:], strict=True)
                for first, last, marked_side in line_spans
                if marked_side == side
            )
            assert highlighted == expected

    _, unchanged_spans = difference_spans(
        [CompareRow("entrypoint", "build", "build")], 44, "BASE", "CAND"
    )
    assert unchanged_spans[-1] == []


def _text(comparison: Comparison, width: int = 200) -> str:
    lines, _ = format_rows(comparison_rows(comparison), width, "BASE", "CAND")
    return "\n".join(lines)


def test_every_limitation_is_shown_in_full(comparison: object) -> None:
    assert isinstance(comparison, Comparison)
    assert comparison.limitations
    lines, _ = difference_spans(comparison_rows(comparison), 60, "BASE", "CAND")
    flowing = " ".join(line.strip().removeprefix("- ") for line in lines)
    assert any(line.startswith("  Limitations  [") for line in lines)
    for limitation in comparison.limitations:
        assert " ".join(limitation.split()) in " ".join(flowing.split())


def test_every_metric_shows_its_evidence_kind(repo: SqliteRunRepository) -> None:
    repo.save(physical_run("BASE", qasm3=physical_bell_qasm(1, 0)))
    repo.save(
        physical_run("CAND", qasm3=physical_bell_qasm(1, 0), counts={"c": {"00": 40, "11": 60}})
    )
    spec = ObservableSpec(name="bell", bitstrings=["00", "11"])
    result = CompareService(repo, {}).compare("BASE", "CAND", [spec])
    floor = result.distribution.sampling_floor
    observable = result.observables[0]
    assert floor is not None and observable.difference is not None
    assert observable.baseline is not None and observable.candidate is not None
    assert observable.difference.newcombe_lower is not None
    assert observable.difference.newcombe_upper is not None
    text = _text(result)
    metrics = [
        floor.null_p50,
        floor.null_p95,
        floor.null_p99,
        floor.p_value,
        observable.baseline.estimate,
        observable.baseline.wilson_lower,
        observable.candidate.wilson_upper,
        observable.difference.delta,
        observable.difference.newcombe_lower,
        observable.difference.newcombe_upper,
    ]
    for metric in (result.distribution.tvd, result.distribution.hellinger_distance, *metrics):
        assert metric is not None
        assert f"({metric.kind.value})" in text
    assert f"Monte Carlo p: {floor.p_value.value:.6g} ({floor.p_value.kind.value})" in text
    assert f"TVD sampling floor p95: {floor.null_p95.value:.6g} (statistical)" in text


def _edges(count: int) -> list[JsonValue]:
    return [[index, index + 1] for index in range(count)]


def test_long_unchanged_list_shows_its_count(comparison: object) -> None:
    assert isinstance(comparison, Comparison)
    edges = SetComparison(
        status="unchanged", common=_edges(120), baseline_only=[], candidate_only=[]
    )
    backend = comparison.backend.model_copy(update={"coupling_edges": edges})
    rows = comparison_rows(comparison.model_copy(update={"backend": backend}))
    row = next(row for row in rows if row.label == "coupling edges")
    assert (row.baseline, row.candidate, row.changed) == ("120 entries", "120 entries", False)


def test_long_changed_list_shows_only_differences_and_the_common_count(
    comparison: object,
) -> None:
    assert isinstance(comparison, Comparison)
    edges = SetComparison(
        status="changed",
        common=_edges(118),
        baseline_only=[[200, 201]],
        candidate_only=[[300, 301], [301, 302]],
    )
    backend = comparison.backend.model_copy(update={"coupling_edges": edges})
    rows = comparison_rows(comparison.model_copy(update={"backend": backend}))
    row = next(row for row in rows if row.label == "coupling edges")
    assert row.changed
    assert row.baseline == "only in baseline: [200, 201]; 118 common"
    assert row.candidate == "only in candidate: [300, 301], [301, 302]; 118 common"


def test_short_lists_are_still_listed(comparison: object) -> None:
    assert isinstance(comparison, Comparison)
    gates = SetComparison(
        status="changed", common=["cx", "rz"], baseline_only=["x"], candidate_only=["sx"]
    )
    backend = comparison.backend.model_copy(update={"basis_gates": gates})
    rows = comparison_rows(comparison.model_copy(update={"backend": backend}))
    row = next(row for row in rows if row.label == "basis gates")
    assert (row.baseline, row.candidate) == ("cx, rz, x", "cx, rz, sx")


def test_comparison_footer_names_neutral_colors_and_the_marker(comparison: object) -> None:
    assert isinstance(comparison, Comparison)
    screens: list[str] = []
    keys: Iterator[str] = iter(["BACKSPACE"])
    ui = InteractiveUI(key_reader=lambda: next(keys), writer=screens.append, height=40, width=200)
    ui.show_comparison(comparison)
    screen = "".join(screens)
    assert "* changed row; changed text: blue baseline, magenta candidate" in screen
    assert "red/green" not in screen
