"""Lossless conversion of provider payloads to JSON-compatible values.

Provider payloads contain Python types JSON cannot represent. They are encoded with explicit
tags so that no information is lost and decoding is unambiguous:

- ``datetime``  -> ``{"$datetime": "<ISO-8601 with offset>"}``
- ``complex``   -> ``{"$complex": [real, imag]}``
- non-finite float -> ``{"$float": "nan" | "inf" | "-inf"}``
- tuple         -> list
- numpy scalar  -> the equivalent Python scalar (via ``.item()``)

Any other type raises ``TypeError``: unknown data is never silently dropped or stringified.
"""

import math
from datetime import date, datetime
from typing import Any

from pydantic import JsonValue


def to_jsonable(value: Any) -> JsonValue:
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        if math.isfinite(value):
            return value
        return {"$float": "nan" if math.isnan(value) else ("inf" if value > 0 else "-inf")}
    if isinstance(value, complex):
        return {"$complex": [to_jsonable(value.real), to_jsonable(value.imag)]}
    if isinstance(value, datetime | date):
        return {"$datetime": value.isoformat()}
    if isinstance(value, dict):
        out: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"non-string mapping key {key!r} ({type(key).__name__})")
            out[key] = to_jsonable(item)
        return out
    if isinstance(value, list | tuple):
        return [to_jsonable(item) for item in value]
    item_method = getattr(value, "item", None)
    if callable(item_method) and type(value).__module__ == "numpy":
        return to_jsonable(item_method())
    raise TypeError(f"cannot losslessly convert {type(value).__module__}.{type(value).__name__}")


_FLOATS = {"nan": math.nan, "inf": math.inf, "-inf": -math.inf}


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _tag(value: dict[str, Any]) -> str | None:
    """The tag of a one-key mapping whose key starts with ``$``, the shape of every
    ``to_jsonable`` tag. A provider mapping of that shape is read as a tag too, and raises
    when the tag is unknown, so it is never decoded silently."""
    if len(value) == 1:
        (key,) = value
        if key.startswith("$"):
            return key
    return None


def from_jsonable(value: Any) -> Any:
    """The inverse of ``to_jsonable``: decodes ``$datetime``, ``$complex`` and ``$float``
    tags, recursively. Lists stay lists. Raises ``ValueError`` on an unknown or malformed
    tag: nothing is guessed."""
    if isinstance(value, list):
        return [from_jsonable(item) for item in value]
    if not isinstance(value, dict):
        return value
    tag = _tag(value)
    if tag is None:
        return {key: from_jsonable(item) for key, item in value.items()}
    payload = value[tag]
    if tag == "$datetime" and isinstance(payload, str):
        try:
            return datetime.fromisoformat(payload)
        except ValueError as exc:
            raise ValueError(f"malformed $datetime tag: {payload!r}") from exc
    if tag == "$complex" and isinstance(payload, list) and len(payload) == 2:
        real, imag = (from_jsonable(part) for part in payload)
        if all(_is_number(part) for part in (real, imag)):
            return complex(real, imag)
    if tag == "$float" and isinstance(payload, str) and payload in _FLOATS:
        return _FLOATS[payload]
    if tag in ("$datetime", "$complex", "$float"):
        raise ValueError(f"malformed {tag} tag: {payload!r}")
    raise ValueError(f"unknown tag {tag!r}")
