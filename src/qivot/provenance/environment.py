"""Python environment provenance."""

import platform
from collections.abc import Iterable
from importlib import metadata

from qivot.core.hashing import hash_json
from qivot.domain.provenance import EnvironmentProvenance

DISTRIBUTIONS = {"qci": "qivot"}
"""Package key -> installed distribution, where they differ. Qivot is distributed as
``qivot`` and still recorded under the key ``qci``, the key every stored run uses (ADR 0009,
section 1; ADR 0010)."""


def package_version(name: str) -> str | None:
    """The installed version of package ``name``, or None if it is not installed."""
    try:
        return metadata.version(DISTRIBUTIONS.get(name, name))
    except metadata.PackageNotFoundError:
        return None


def collect_environment(packages: Iterable[str]) -> EnvironmentProvenance:
    """Collect interpreter details and the versions of Qivot (key ``qci``) and ``packages``."""
    names = sorted({"qci", *packages})
    fields = {
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "packages": {name: package_version(name) for name in names},
    }
    return EnvironmentProvenance.model_validate({**fields, "config_hash": hash_json(fields)})
