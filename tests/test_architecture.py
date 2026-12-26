"""Boundary rules from docs/architecture.md and ADR 0002."""

import ast
import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "qivot"
PROVIDER_SDKS = ("qiskit", "qiskit_ibm_runtime", "qiskit_aer")


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
    return found


def _violations(paths: list[Path]) -> list[str]:
    bad = []
    for path in paths:
        for module in _imported_modules(path):
            if module.split(".")[0] in PROVIDER_SDKS:
                bad.append(f"{path.relative_to(SRC)} imports {module}")
    return bad


def test_domain_and_core_never_import_provider_sdks() -> None:
    paths = sorted((SRC / "domain").rglob("*.py")) + sorted((SRC / "core").rglob("*.py"))
    assert paths, "expected domain/core sources"
    assert _violations(paths) == []


def test_only_adapters_import_provider_sdks() -> None:
    paths = [p for p in SRC.rglob("*.py") if "adapters" not in p.relative_to(SRC).parts]
    assert _violations(paths) == []


def test_importing_neutral_layers_does_not_load_qiskit() -> None:
    code = (
        "import sys; import qivot.domain.run, qivot.domain.comparison, qivot.core.ports, "
        "qivot.services.run_service, qivot.services.compare_service, qivot.compare.footprint, "
        "qivot.compare.hardware, qivot.compare.distribution, qivot.compare.divergence, "
        "qivot.compare.sampling, "
        "qivot.compare.sections, "
        "qivot.adapters.qiskit_ibm.calibration, qivot.cli.app, qivot.cli.render_compare, "
        "qivot.domain.snapshot, qivot.storage.snapshots, qivot.services.snapshot_service, "
        "qivot.adapters.qiskit_ibm.live, qivot.adapters.qiskit_ibm.redact, "
        "qivot.compare.snapshots, "
        "qivot.services.snapshot_compare_service, qivot.cli.render_snapshot_compare, "
        "qivot.compare.run_snapshot, qivot.services.run_snapshot_compare_service, "
        "qivot.cli.render_run_snapshot_compare, qivot.services.backfill_service, "
        "qivot.adapters.qiskit_ibm.historical, qivot.adapters.qiskit_ibm.extra, "
        "qivot.domain.checks, qivot.compare.checks, qivot.services.check_service, "
        "qivot.cli.render_check; "
        "print(sorted(m for m in sys.modules if m.split('.')[0] in "
        f"{PROVIDER_SDKS!r}))"
    )
    # Scrub the environment so the child cannot pick up an already-imported qiskit
    # through PYTHONPATH or sitecustomize. SYSTEMROOT must survive: on Windows,
    # asyncio imports _overlapped, and Winsock fails with WinError 10106 without it.
    env = {"PYTHONPATH": str(SRC.parent)}
    if (systemroot := os.environ.get("SYSTEMROOT")) is not None:
        env["SYSTEMROOT"] = systemroot
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    assert out.stdout.strip() == "[]"


def test_selectors_are_pure() -> None:
    """Selector resolution has no SQL and no provider import (ADR 0009, section 5)."""
    imported = _imported_modules(SRC / "core" / "selectors.py")
    assert {m.split(".")[0] for m in imported} <= {"re", "collections", "typing", "qivot"}
    assert {m for m in imported if m.startswith("qivot")} == {"qivot.core.errors"}
