"""Shared utility functions used across pipeline stages."""

from __future__ import annotations

import math
from typing import Any

from pandas import NA as _PANDAS_NA
from pandas import NaT as _PANDAS_NAT
from pandas import isna as _pandas_isna


def unique_names(names: list[str]) -> list[str]:
    """Append numeric suffixes until every name is unique.

    Generated suffixes are checked against all previously allocated names, so
    a suffix such as ``_2`` cannot collide with a natural name that already
    exists in the input.

    Args:
        names: Candidate names in their original order.

    Returns:
        Unique names preserving the original order.
    """
    used: set[str] = set()
    next_suffix: dict[str, int] = {}
    result: list[str] = []
    for name in names:
        candidate: str = name
        if candidate in used:
            suffix: int = next_suffix.get(name, 1)
            while candidate in used:
                suffix += 1
                candidate = f"{name}_{suffix}"
            next_suffix[name] = suffix
        used.add(candidate)
        result.append(candidate)
    return result


def is_blank(value: Any) -> bool:
    """Return ``True`` if *value* should be treated as blank/missing.

    Uses exact-type fast paths for common scalar values and then falls back to
    module-level pandas missing-value detection for other scalar types.

    Args:
        value: Scalar cell value to inspect.

    Returns:
        True when the value is blank, NaN/NA/NaT, or whitespace-only text.
    """
    if value is None:
        return True
    value_type: type = type(value)
    if value_type is str:
        return not value.strip()
    if value_type is bool or value_type is int:
        return False
    if value_type is float:
        return math.isnan(value)
    if value is _PANDAS_NA or value is _PANDAS_NAT:
        return True
    try:
        return bool(_pandas_isna(value))
    except (TypeError, ValueError):
        return False
