"""The rename to Qivot keeps every stored or hashed identifier (ADR 0010).

The expected IDs were computed with the package before the rename (``qci``, commit 18ae462)
for the same inputs. A stored record, a store file or a comparison ID must not depend on the
product's name.
"""

from typing import get_type_hints

from qivot.compare.run_snapshot import run_snapshot_comparison_id
from qivot.compare.snapshots import snapshot_comparison_id
from qivot.compare.summary import METHOD
from qivot.core.hashing import hash_json
from qivot.domain.comparison import ComparisonPolicy, ObservableSpec
from qivot.domain.run import Run
from qivot.domain.snapshot import (
    HISTORICAL_LOOKUP_METHOD_VERSION,
    RUN_SNAPSHOT_COMPARISON_METHOD_VERSION,
    SNAPSHOT_COMPARISON_METHOD_VERSION,
)
from qivot.provenance.environment import DISTRIBUTIONS, collect_environment
from qivot.services.compare_service import ENGINE_VERSION, comparison_id
from qivot.storage.location import DB_FILENAME

BELL = [ObservableSpec(name="bell", bitstrings=["00", "11"])]


def test_stored_identifiers_are_unchanged() -> None:
    assert ComparisonPolicy().version == "qci.compare.v3"
    assert ENGINE_VERSION == "qci.compare.engine.4"
    assert SNAPSHOT_COMPARISON_METHOD_VERSION == "qci.compare.snapshot.1"
    assert RUN_SNAPSHOT_COMPARISON_METHOD_VERSION == "qci.compare.run_snapshot.1"
    assert HISTORICAL_LOOKUP_METHOD_VERSION == "qci.snapshot.backfill.1"
    assert METHOD == "qci.summary.magnitude"
    assert DB_FILENAME == "qci.db"
    assert "qci_version" in get_type_hints(Run)


def test_the_environment_key_stays_qci_and_holds_the_qivot_version() -> None:
    assert DISTRIBUTIONS == {"qci": "qivot"}
    assert list(collect_environment(()).packages) == ["qci"]


def test_comparison_ids_equal_those_computed_before_the_rename() -> None:
    policy_hash = hash_json(ComparisonPolicy())
    assert policy_hash == (
        "sha256:fd22c4464e3fa205c3605fbee7fb5dd0199fb7358761bdc624ed3b248c9b36ff"
    )
    assert comparison_id("BASE", "CAND", policy_hash, BELL) == (
        "sha256:f5e037f8c9f855bd860c4e71081ea932873a1c5968371fde9313d4b96d1da237"
    )
    assert comparison_id("BASE", "CAND", policy_hash, []) == (
        "sha256:82a881800ef7eaf78c4e910e75fa60284fdd47bc68d1ffd10ca93214fc261694"
    )
    assert snapshot_comparison_id("FEZ-A", "FEZ-B", "FAKEFEZRUN", True) == (
        "sha256:320005ee14c3b09b8401987527ad7f37f837e030db5c62b828d0570b16aaaae7"
    )
    assert run_snapshot_comparison_id("RUN", "LIVE") == (
        "sha256:bd9f8ab884af273d3244922ca97643113f92b2749aa985f44fbdd059dcb4a2a3"
    )
