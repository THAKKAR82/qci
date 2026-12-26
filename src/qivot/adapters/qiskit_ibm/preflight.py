"""Pre-flight compilation against a target built from a stored IBM snapshot (ADR 0011,
section 7, with amendment f).

The stored configuration and properties, without their redacted entries, are decoded with
``from_jsonable`` and passed to the
installed ``convert_to_target`` with options fixed here. The workload is compiled with the same
``transpile`` call as ``qivot run``, except that the target replaces the backend. No account,
no network, nothing executed and nothing stored.
"""

from collections.abc import Mapping
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from qiskit import transpile
from qiskit.transpiler import Target
from qiskit_ibm_runtime.models import BackendConfiguration, BackendProperties
from qiskit_ibm_runtime.utils.backend_converter import convert_to_target

from qivot.adapters.qiskit_ibm.adapter import (
    QiskitWorkloadLoader,
    _native_circuit,
    compiler_info,
    layout_of,
)
from qivot.adapters.qiskit_ibm.jsonable import from_jsonable
from qivot.adapters.qiskit_ibm.redact import is_redaction_tag
from qivot.adapters.qiskit_ibm.summarize import summarize_circuit
from qivot.core.errors import PreflightCompilationError
from qivot.core.ports import LoadedWorkload, PreflightOutput, WorkloadLoader
from qivot.domain.ages import PreflightTarget
from qivot.domain.circuit import CompileConfig
from qivot.domain.snapshot import CalibrationSnapshot

TARGET_BUILDER = "qiskit_ibm_runtime.utils.backend_converter.convert_to_target"
TARGET_OPTIONS: Mapping[str, bool] = {
    "include_control_flow": True,
    "include_fractional_gates": False,
    "filter_faulty": True,
}
"""Fixed for ``qivot.footprint_ages.preflight.1``: fractional gates off (as a default runtime
backend), faulty qubits and gates filtered (the converter's default), and control flow kept
(the converter's default), so a dynamic circuit compiles and its footprint is reported as
unsupported rather than raising (amendment f)."""

TRANSLATION_PLUGIN = "ibm_dynamic_circuits"
"""The translation stage plugin IBM's runtime backends name (``IBMBackend``
``get_translation_stage_plugin``). A bare target names none, and the pre-flight does not
apply it (amendment f)."""

STAGES_NOT_APPLIED = (
    f"the translation stage plugin {TRANSLATION_PLUGIN}, which the provider's runtime backends "
    "name; the plain target was used, as qivot run uses for a fake backend",
)
PACKAGES = ("qiskit", "qiskit-ibm-runtime")


def omit_redacted(value: Any) -> Any:
    """``value`` without the mapping entries whose value was redacted at capture (ADR 0005,
    section 4), such as the configuration's ``url``: the original is not stored, so nothing is
    passed for it. A redaction tag anywhere else is left for ``from_jsonable`` to refuse."""
    if isinstance(value, Mapping):
        return {k: omit_redacted(v) for k, v in value.items() if not is_redaction_tag(v)}
    if isinstance(value, list):
        return [omit_redacted(item) for item in value]
    return value


def build_target(provider_raw: Mapping[str, Any]) -> Target:
    """The transpiler target of a stored snapshot's configuration and properties, with the
    fixed options. Raises ``PreflightCompilationError`` when a payload is missing or cannot
    be decoded or converted."""
    configuration = provider_raw.get("configuration")
    properties = provider_raw.get("properties")
    if not isinstance(configuration, Mapping):
        raise PreflightCompilationError("the snapshot has no configuration payload")
    if properties is not None and not isinstance(properties, Mapping):
        raise PreflightCompilationError("the snapshot's properties payload is not a mapping")
    try:
        config = BackendConfiguration.from_dict(from_jsonable(omit_redacted(configuration)))
        props = (
            BackendProperties.from_dict(from_jsonable(omit_redacted(properties)))
            if properties
            else None
        )
        return convert_to_target(config, props, **TARGET_OPTIONS)
    except Exception as exc:
        raise PreflightCompilationError(
            f"cannot build a target from the stored payloads: {type(exc).__name__}: {exc}"
        ) from exc


def compile_for_target(
    workload: LoadedWorkload, target: Target, config: CompileConfig
) -> PreflightOutput:
    """``qivot run``'s transpiler call, with ``target`` in place of the backend."""
    circuit = _native_circuit(workload.native)
    try:
        compiled = transpile(
            circuit,
            target=target,
            optimization_level=config.optimization_level,
            seed_transpiler=config.seed_transpiler,
        )
    except Exception as exc:
        raise PreflightCompilationError(
            f"the pre-flight compilation raised {type(exc).__name__}: {exc}"
        ) from exc
    return PreflightOutput(
        transpiled=summarize_circuit(compiled),
        layout=layout_of(compiled),
        compiler=compiler_info(),
    )


def _installed(distribution: str) -> str | None:
    try:
        return version(distribution)
    except PackageNotFoundError:
        return None


class IbmPreflightCompiler:
    """``PreflightCompiler`` for stored IBM snapshots."""

    def __init__(self) -> None:
        self._loader = QiskitWorkloadLoader()

    @property
    def loader(self) -> WorkloadLoader:
        return self._loader

    @property
    def target(self) -> PreflightTarget:
        return PreflightTarget(
            builder=TARGET_BUILDER,
            options=dict(TARGET_OPTIONS),
            stages_not_applied=list(STAGES_NOT_APPLIED),
        )

    def packages(self) -> dict[str, str | None]:
        return {name: _installed(name) for name in PACKAGES}

    def compile(
        self, workload: LoadedWorkload, snapshot: CalibrationSnapshot, config: CompileConfig
    ) -> PreflightOutput:
        return compile_for_target(workload, build_target(snapshot.provider_raw), config)
