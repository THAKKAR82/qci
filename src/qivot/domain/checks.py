"""User-defined checks (M2a, ADR 0013): the check file, its validation and the report.

A check file is TOML (``schema = "qivot.checks.1"``) read with ``tomllib``. This version
evaluates two kinds, ``calibration_value`` and ``calibration_age``. The whole file is
validated before any store is opened: every error names the check and the key, and an
invalid file is a usage error. A report is never stored (ADR 0013, section f), so no upcast
exists.
"""

import math
import re
import tomllib
from enum import StrEnum
from typing import Any, Literal

from pydantic import AwareDatetime, Field, NonNegativeInt

from qivot.domain.base import DomainModel
from qivot.domain.comparison import OperationRef, ResourceKind
from qivot.domain.metric import Metric

CHECK_FILE_SCHEMA = "qivot.checks.1"
CHECK_POLICY_VERSION = "qivot.check.v1"
"""Covers the outcome rules, the snapshot rule and the summary; hashed into
``check_report_id``."""
CALIBRATION_VALUE_METHOD = "qivot.check.calibration_value"
CALIBRATION_AGE_METHOD = "qivot.check.calibration_age"
METHOD_VERSION = "1"

NO_LIMIT = "no_limit"
NoLimit = Literal["no_limit"]
RUN_ID_LENGTH = 26
_RUN_ID = re.compile(r"[0-9A-Z]{26}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
NAME_MAX_LENGTH = 64

LIMITATIONS: dict[int, str] = {
    1: (
        "A check reports whether the condition written in the file was met by stored records. "
        "It does not say why a value differs, and it does not judge a result."
    ),
    5: (
        "Calibration values and dates are the provider's, compared with the limit as given, "
        "with no unit conversion. A reported value can cross a limit between re-measurements "
        "while the device does not change in the same way."
    ),
    7: "This outcome is not stored.",
    8: (
        "A calibration check watches the physical qubits and gates of the run named as its "
        "footprint run. A later compilation of the workload that uses other qubits is not "
        "followed."
    ),
}
"""ADR 0013 section h, by number. Limitations 2, 3, 4 and 6 are about observable checks, which
this version does not evaluate."""


class CheckFileError(Exception):
    """The check file is invalid. A usage error: exit 2, nothing opened."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("\n".join(errors))
        self.errors = errors


# --- the file --------------------------------------------------------------------------------


class CalibrationValueCheck(DomainModel):
    name: str
    kind: Literal["calibration_value"] = "calibration_value"
    device: str
    footprint_run: str
    operation: str | None
    parameter: str
    unit: str
    """As the provider reports it; ``""`` means no unit. Compared, never converted."""
    when: Literal["any_above", "any_below"]
    limit: int | float
    """As written in the file."""
    snapshot_max_age_hours: int | NoLimit


class CalibrationAgeCheck(DomainModel):
    name: str
    kind: Literal["calibration_age"] = "calibration_age"
    device: str
    footprint_run: str
    operation: str | None
    parameter: str
    older_than_hours: int
    snapshot_max_age_hours: int | NoLimit


CalibrationCheck = CalibrationValueCheck | CalibrationAgeCheck


class CheckFile(DomainModel):
    file_schema: Literal["qivot.checks.1"] = "qivot.checks.1"
    checks: list[CalibrationCheck]


_COMMON = ("name", "kind", "device", "footprint_run", "operation", "parameter")
_KEYS: dict[str, tuple[str, ...]] = {
    "calibration_value": (*_COMMON, "unit", "when", "limit", "snapshot_max_age_hours"),
    "calibration_age": (*_COMMON, "older_than_hours", "snapshot_max_age_hours"),
}
_OPTIONAL = {"operation"}
_UNSUPPORTED_KINDS = {"observable"}


def _kind_name(value: object) -> str:
    return {bool: "a boolean", int: "a whole number", float: "a number", str: "a string"}.get(
        type(value), f"a TOML {type(value).__name__}"
    )


class _Checker:
    """Collects every error of one check, each naming the check and the key."""

    def __init__(self, label: str, table: dict[str, Any], errors: list[str]) -> None:
        self.label = label
        self.table = table
        self.errors = errors

    def error(self, key: str, message: str) -> None:
        self.errors.append(f"{self.label}: key '{key}': {message}")

    def text(self, key: str, *, empty: bool = False) -> str | None:
        value = self.table.get(key)
        if not isinstance(value, str):
            self.error(key, f"must be a string, not {_kind_name(value)}")
            return None
        if not empty and not value.strip():
            self.error(key, "must not be empty")
            return None
        return value

    def number(self, key: str) -> int | float | None:
        """A finite number. Booleans, nan and infinities are refused (amendment b)."""
        value = self.table.get(key)
        if isinstance(value, bool) or not isinstance(value, int | float):
            self.error(key, f"must be a finite number, not {_kind_name(value)}")
            return None
        if not math.isfinite(value):
            self.error(key, f"must be a finite number, not {value}")
            return None
        return value

    def hours(self, key: str, *, no_limit: bool) -> int | NoLimit | None:
        """Whole hours, 0 or more, or ``"no_limit"`` where the key allows it."""
        value = self.table.get(key)
        allowed = (
            'a whole number of hours, 0 or more, or "no_limit"'
            if no_limit
            else ("a whole number of hours, 0 or more")
        )
        if no_limit and value == NO_LIMIT:
            return "no_limit"
        if isinstance(value, bool) or not isinstance(value, int):
            shown = value if isinstance(value, float) else _kind_name(value)
            if isinstance(value, str):
                shown = repr(value)
            self.error(key, f"must be {allowed}, not {shown}")
            return None
        if value < 0:
            self.error(key, f"must be {allowed}, not {value}")
            return None
        return value


def _check_name(raw: object, index: int, errors: list[str]) -> str | None:
    label = f"check {index}"
    if not isinstance(raw, str):
        errors.append(f"{label}: key 'name': must be a string, not {_kind_name(raw)}")
        return None
    if not (_NAME.fullmatch(raw) and len(raw) <= NAME_MAX_LENGTH):
        errors.append(
            f"{label}: key 'name': {raw!r} must start with a letter or digit and hold only "
            f"letters, digits, '.', '_' and '-', at most {NAME_MAX_LENGTH} characters"
        )
        return None
    return raw


def _check(table: dict[str, Any], index: int, errors: list[str]) -> CalibrationCheck | None:
    name = _check_name(table.get("name"), index, errors) if "name" in table else None
    if "name" not in table:
        errors.append(f"check {index}: key 'name': missing")
    label = f"check '{name}'" if name else f"check {index}"
    kind = table.get("kind")
    if kind in _UNSUPPORTED_KINDS:
        errors.append(
            f"{label}: key 'kind': {kind!r} is a kind of ADR 0013, and this version does not "
            "support it yet; this version evaluates 'calibration_value' and 'calibration_age'"
        )
        return None
    if kind not in _KEYS:
        shown = repr(kind) if isinstance(kind, str) else _kind_name(kind)
        if "kind" not in table:
            shown = "missing"
        errors.append(
            f"{label}: key 'kind': {shown}; must be 'calibration_value' or 'calibration_age'"
        )
        return None
    allowed = _KEYS[kind]
    before = len(errors)
    for key in sorted(set(table) - set(allowed)):
        errors.append(f"{label}: key '{key}': not a key of a {kind} check")
    for key in allowed:
        if key not in table and key not in _OPTIONAL:
            errors.append(f"{label}: key '{key}': missing")
    c = _Checker(label, table, errors)
    present = set(table)
    device = c.text("device") if "device" in present else None
    run = c.text("footprint_run") if "footprint_run" in present else None
    if run is not None and not _RUN_ID.fullmatch(run):
        c.error(
            "footprint_run",
            f"{run!r} is not a full run ID: give all {RUN_ID_LENGTH} characters, not a prefix "
            "or a selector",
        )
    operation = c.text("operation") if "operation" in present else None
    parameter = c.text("parameter") if "parameter" in present else None
    max_age = (
        c.hours("snapshot_max_age_hours", no_limit=True)
        if "snapshot_max_age_hours" in present
        else None
    )
    if kind == "calibration_value":
        unit = c.text("unit", empty=True) if "unit" in present else None
        raw_when = table.get("when")
        when: Literal["any_above", "any_below"] = "any_above"
        if raw_when == "any_below":
            when = "any_below"
        elif "when" in present and raw_when != "any_above":
            shown = repr(raw_when) if isinstance(raw_when, str) else _kind_name(raw_when)
            c.error("when", f"must be 'any_above' or 'any_below', not {shown}")
        limit = c.number("limit") if "limit" in present else None
        if len(errors) > before:
            return None
        return CalibrationValueCheck(
            name=str(name),
            device=str(device),
            footprint_run=str(run),
            operation=operation,
            parameter=str(parameter),
            unit=str(unit),
            when=when,
            limit=limit if limit is not None else 0,
            snapshot_max_age_hours=max_age if max_age is not None else 0,
        )
    older = c.hours("older_than_hours", no_limit=False) if "older_than_hours" in present else None
    if len(errors) > before:
        return None
    return CalibrationAgeCheck(
        name=str(name),
        device=str(device),
        footprint_run=str(run),
        operation=operation,
        parameter=str(parameter),
        older_than_hours=int(older if isinstance(older, int) else 0),
        snapshot_max_age_hours=max_age if max_age is not None else 0,
    )


def parse_check_file(data: bytes) -> CheckFile:
    """The validated file. Raises ``CheckFileError`` with every error found."""
    try:
        document = tomllib.loads(data.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise CheckFileError([f"the file is not UTF-8 text: {exc}"]) from exc
    except tomllib.TOMLDecodeError as exc:
        raise CheckFileError([f"the file is not valid TOML: {exc}"]) from exc
    errors: list[str] = []
    for key in sorted(set(document) - {"schema", "check"}):
        errors.append(f"file: key '{key}': not a top-level key of {CHECK_FILE_SCHEMA}")
    schema = document.get("schema")
    if schema != CHECK_FILE_SCHEMA:
        shown = "missing" if "schema" not in document else repr(schema)
        errors.append(f"file: key 'schema': {shown}; must be {CHECK_FILE_SCHEMA!r}")
    tables = document.get("check")
    if not isinstance(tables, list) or not tables:
        errors.append("file: key 'check': at least one [[check]] table is required")
        tables = []
    checks: list[CalibrationCheck] = []
    seen: set[str] = set()
    for index, table in enumerate(tables, start=1):
        if not isinstance(table, dict):
            errors.append(f"check {index}: must be a [[check]] table")
            continue
        name = table.get("name")
        if isinstance(name, str):
            if name in seen:
                errors.append(f"check '{name}': key 'name': another check has the same name")
            seen.add(name)
        check = _check(table, index, errors)
        if check is not None:
            checks.append(check)
    if errors:
        raise CheckFileError(errors)
    return CheckFile(checks=checks)


# --- the report ------------------------------------------------------------------------------


class CheckOutcome(StrEnum):
    MET = "met"
    NOT_MET = "not_met"
    NOT_EVALUATED = "not_evaluated"


class CheckSnapshot(DomainModel):
    """The snapshot a calibration check used: the device's snapshot with the newest live
    capture at or before ``as_of`` (ADR 0013, section j)."""

    snapshot_id: str
    provider: str
    backend_name: str
    calibrated_at: AwareDatetime | None
    newest_live_capture_at: AwareDatetime
    capture_to_as_of: Metric
    """``as_of`` minus the newest live capture at or before it, in seconds."""
    max_age_hours: int | NoLimit
    """The file's ``snapshot_max_age_hours``: an age exactly at it is still used."""


class CheckFootprint(DomainModel):
    """The fixed footprint a calibration check watches (amendment c)."""

    run_id: str
    backend_name: str | None
    qubits: list[int]
    operations: list[OperationRef]
    """Distinct operations on ordered qubits, sorted."""
    mapped_device: str | None
    """Set when the run is on a fake listed against the device."""
    mapping_source: str | None
    """The explicit list that maps the fake to the device, when ``mapped_device`` is set."""
    presence_checked: bool


class ResourceReading(DomainModel):
    """One footprint resource matching the check's operation (or qubits) and parameter."""

    resource_kind: ResourceKind
    operation: str | None
    qubits: tuple[int, ...]
    value: float | str | None
    """As the provider gave it; None means not reported or unavailable, never zero."""
    unit: str | None
    measured_at: AwareDatetime | None
    age_at_as_of: Metric | None
    beyond_limit: bool | None
    """None when the resource has no usable value (or age), with ``unusable_reason``."""
    unusable_reason: str | None


class ReportedExtreme(DomainModel):
    """The largest value (``any_above``), the smallest value (``any_below``) or the oldest age
    among the matching resources with a usable value or age, and every resource holding it.
    Printed for every check that has a usable value or age, whatever its outcome."""

    which: Literal["largest_value", "smallest_value", "oldest_age"]
    value: float | None
    """For a value check: the provider's value as given."""
    unit: str | None
    """For a value check: the unit, which equals the file's."""
    age_at_as_of: Metric | None
    """For an age check: the oldest ``age_at_as_of``."""
    measured_at: AwareDatetime | None
    """For an age check: the provider's date of the oldest value."""
    resources: list[tuple[int, ...]]
    """The qubits of every matching resource holding it, sorted."""
    covers: Literal["all_matching_resources", "resources_with_usable_value"]
    """``resources_with_usable_value`` when some matching resource has no usable value or age:
    the figure then covers only the resources that have one."""
    resources_covered: NonNegativeInt
    """Distinct matching resources with at least one usable value or age."""


class CheckResult(DomainModel):
    name: str
    kind: Literal["calibration_value", "calibration_age"]
    method: str
    method_version: str
    outcome: CheckOutcome
    condition: str
    """The condition in the file's terms."""
    device: str
    footprint_run: str
    operation: str | None
    parameter: str
    unit: str | None
    when: Literal["any_above", "any_below"] | None
    limit: int | float | None
    older_than_hours: int | None
    snapshot_max_age_hours: int | NoLimit
    snapshot: CheckSnapshot | None
    footprint: CheckFootprint | None
    watched_resources: list[tuple[int, ...]] = Field(default_factory=list)
    """The qubits of every footprint resource matching the check's operation (or the
    footprint's qubits), sorted: the hardware the check watches."""
    matching_resources: NonNegativeInt
    """Distinct matching resources. The counts below are of distinct resources too."""
    beyond_limit: NonNegativeInt
    """Resources with at least one entry beyond the limit."""
    within_limit: NonNegativeInt
    """Resources whose every entry is usable and none beyond the limit."""
    without_usable: NonNegativeInt
    """Resources with no entry beyond the limit and at least one entry without a usable
    value (or age)."""
    extreme: ReportedExtreme | None = None
    """None when no matching resource has a usable value or age."""
    readings: list[ResourceReading] = Field(default_factory=list)
    """One per provider entry: a resource reported twice has two readings."""
    reasons: list[str] = Field(default_factory=list)
    """Why the check could not be evaluated; empty otherwise."""
    available: list[str] = Field(default_factory=list)
    """The footprint's operations and parameters, listed when nothing matched (amendment a)."""
    notes: list[str] = Field(default_factory=list)


class OutcomeCount(DomainModel):
    count: NonNegativeInt
    checks: list[str]
    """Names in file order."""


class CheckSummary(DomainModel):
    met: OutcomeCount
    not_met: OutcomeCount
    not_evaluated: OutcomeCount


class CheckFileRef(DomainModel):
    path: str
    """As given on the command line."""
    sha256: str
    file_schema: str


class CheckReport(DomainModel):
    """The outcome of every check of one file at ``as_of``. Never stored."""

    schema_version: Literal[1] = 1
    check_report_id: str
    """Hash of the file's SHA-256, ``as_of``, the policy version and each check's name and
    snapshot ID."""
    policy_version: str
    file: CheckFileRef
    as_of: AwareDatetime
    as_of_source: Literal["given", "now"]
    summary: CheckSummary
    checks: list[CheckResult]
    limitations: list[str]
