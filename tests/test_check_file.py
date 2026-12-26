"""Validation of the check file (M2a, ADR 0013 section g, amendment b). No store is used.

Every error names the check and the key; every error of a file is reported at once.
"""

import pytest

from check_data import (
    CHECK_FILE,
    DEVICE,
    RUN_ID,
    Raw,
    age_check,
    check_file,
    value_check,
)
from qivot.domain.checks import (
    CalibrationAgeCheck,
    CalibrationValueCheck,
    CheckFileError,
    parse_check_file,
)


def errors(text: str | bytes) -> list[str]:
    with pytest.raises(CheckFileError) as info:
        parse_check_file(text if isinstance(text, bytes) else text.encode())
    return info.value.errors


def test_the_example_file_parses_with_every_value_as_written() -> None:
    parsed = parse_check_file(CHECK_FILE.encode())
    assert parsed.file_schema == "qivot.checks.1"
    cz, t1_low, t1_age = parsed.checks
    assert cz == CalibrationValueCheck(
        name="cz-error",
        device=DEVICE,
        footprint_run=RUN_ID,
        operation="cz",
        parameter="gate_error",
        unit="",
        when="any_above",
        limit=0.005,
        snapshot_max_age_hours=26,
    )
    assert isinstance(t1_low, CalibrationValueCheck)
    assert t1_low.operation is None and t1_low.limit == 50 and isinstance(t1_low.limit, int)
    assert t1_low.when == "any_below" and t1_low.unit == "us"
    assert t1_age == CalibrationAgeCheck(
        name="t1-age",
        device=DEVICE,
        footprint_run=RUN_ID,
        operation=None,
        parameter="T1",
        older_than_hours=48,
        snapshot_max_age_hours="no_limit",
    )


NUMERIC_KEYS = [
    (value_check, "limit"),
    (value_check, "snapshot_max_age_hours"),
    (age_check, "older_than_hours"),
    (age_check, "snapshot_max_age_hours"),
]


@pytest.mark.parametrize("make, key", NUMERIC_KEYS)
@pytest.mark.parametrize("raw", ["nan", "inf", "-inf", "+inf", "true", "false"])
def test_non_finite_numbers_and_booleans_are_refused_in_every_numeric_key(
    make: object, key: str, raw: str
) -> None:
    """Amendment b: nan, infinities and booleans, which TOML allows, are usage errors."""
    assert callable(make)
    (error,) = errors(check_file(make("c1", **{key: Raw(raw)})))
    assert error.startswith(f"check 'c1': key '{key}': must be ")


@pytest.mark.parametrize(
    "key, raw, shown",
    [
        ("snapshot_max_age_hours", "26.5", "26.5"),
        ("snapshot_max_age_hours", "26.0", "26.0"),
        ("snapshot_max_age_hours", "-1", "-1"),
        ("snapshot_max_age_hours", '"26"', "'26'"),
        ("snapshot_max_age_hours", '"No_Limit"', "'No_Limit'"),
        ("older_than_hours", '"no_limit"', "'no_limit'"),
        ("older_than_hours", "-3", "-3"),
    ],
)
def test_hours_are_whole_and_not_negative(key: str, raw: str, shown: str) -> None:
    (error,) = errors(check_file(age_check("a1", **{key: Raw(raw)})))
    assert error.startswith(f"check 'a1': key '{key}': must be a whole number of hours")
    assert error.endswith(f"not {shown}")


def test_no_limit_is_accepted_only_where_written_out() -> None:
    parsed = parse_check_file(check_file(value_check(snapshot_max_age_hours="no_limit")).encode())
    assert parsed.checks[0].snapshot_max_age_hours == "no_limit"
    (error,) = errors(check_file(value_check(snapshot_max_age_hours=None)))
    assert error == "check 'v': key 'snapshot_max_age_hours': missing"


def test_zero_hours_and_integer_limits_are_accepted() -> None:
    parsed = parse_check_file(
        check_file(age_check(older_than_hours=0, snapshot_max_age_hours=0)).encode()
    )
    check = parsed.checks[0]
    assert isinstance(check, CalibrationAgeCheck)
    assert (check.older_than_hours, check.snapshot_max_age_hours) == (0, 0)
    parsed = parse_check_file(check_file(value_check(limit=-2)).encode())
    assert parsed.checks[0] == parsed.checks[0].model_copy(update={"limit": -2})


def test_observable_is_refused_as_not_supported_yet() -> None:
    table = (
        '[[check]]\nname = "ghz"\nkind = "observable"\n'
        'observable = { name = "ghz", bitstrings = ["000", "111"] }\n'
    )
    (error,) = errors(check_file(table))
    assert error.startswith("check 'ghz': key 'kind': 'observable' is a kind of ADR 0013")
    assert "this version does not support it yet" in error


def test_every_error_of_the_file_is_reported_with_its_check_and_key() -> None:
    text = check_file(
        value_check("v1", limit=Raw("nan"), when="above", colour="red"),
        age_check("a1", parameter=None, older_than_hours=Raw("true")),
        value_check("v1"),
    )
    assert errors(text) == [
        "check 'v1': key 'colour': not a key of a calibration_value check",
        "check 'v1': key 'when': must be 'any_above' or 'any_below', not 'above'",
        "check 'v1': key 'limit': must be a finite number, not nan",
        "check 'a1': key 'parameter': missing",
        "check 'a1': key 'older_than_hours': must be a whole number of hours, 0 or more, "
        "not a boolean",
        "check 'v1': key 'name': another check has the same name",
    ]


@pytest.mark.parametrize(
    "keys, expected",
    [
        ({"footprint_run": "01JEXAMPLE"}, "is not a full run ID"),
        ({"footprint_run": "latest"}, "is not a full run ID"),
        ({"footprint_run": "ibm_example:latest"}, "is not a full run ID"),
        ({"footprint_run": RUN_ID.lower()}, "is not a full run ID"),
        ({"footprint_run": 12}, "must be a string, not a whole number"),
        ({"device": ""}, "must not be empty"),
        ({"device": None}, "missing"),
        ({"operation": ""}, "must not be empty"),
        ({"parameter": Raw("1.5")}, "must be a string, not a number"),
        ({"unit": None}, "missing"),
        ({"unit": Raw("false")}, "must be a string, not a boolean"),
        ({"limit": "0.01"}, "must be a finite number, not a string"),
    ],
)
def test_wrong_values_name_the_check_and_the_key(keys: dict[str, object], expected: str) -> None:
    (error,) = errors(check_file(value_check("v1", **keys)))
    key = next(iter(keys))
    assert error.startswith(f"check 'v1': key '{key}': ")
    assert expected in error


@pytest.mark.parametrize(
    "text, expected",
    [
        ("", "file: key 'schema': missing; must be 'qivot.checks.1'"),
        ('schema = "qivot.checks.2"\n', "file: key 'schema': 'qivot.checks.2'"),
        ('schema = "qivot.checks.1"\n', "file: key 'check': at least one [[check]] table"),
        ('schema = "qivot.checks.1"\nother = 1\n', "file: key 'other': not a top-level key"),
        ('schema = "qivot.checks.1"\ncheck = 3\n', "file: key 'check': at least one"),
        ("schema = \n", "the file is not valid TOML"),
    ],
)
def test_file_level_errors(text: str, expected: str) -> None:
    assert any(e.startswith(expected) for e in errors(text)), errors(text)


def test_a_file_that_is_not_utf8_is_refused() -> None:
    assert errors(b'schema = "\xff"\n')[0].startswith("the file is not UTF-8 text")


@pytest.mark.parametrize(
    "name, expected",
    [
        ("", "must start with a letter or digit"),
        ("two words", "must start with a letter or digit"),
        ("a,b", "must start with a letter or digit"),
        ("x" * 65, "at most 64 characters"),
    ],
)
def test_names_are_short_identifiers(name: str, expected: str) -> None:
    (error,) = errors(check_file(value_check(name)))
    assert error.startswith("check 1: key 'name': ")
    assert expected in error


def test_kind_errors() -> None:
    (missing,) = errors(check_file('[[check]]\nname = "k"\n'))
    assert (
        missing
        == "check 'k': key 'kind': missing; must be 'calibration_value' or 'calibration_age'"
    )
    (wrong,) = errors(check_file('[[check]]\nname = "k"\nkind = "distribution"\n'))
    assert wrong.startswith("check 'k': key 'kind': 'distribution'; must be")
