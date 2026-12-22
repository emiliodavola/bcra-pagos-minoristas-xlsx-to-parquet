"""Shared utility functions used across pipeline stages."""

from __future__ import annotations

import math
from typing import Any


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

    Handles ``None``, NaN, whitespace-only strings, and common numpy/pandas
    missing-value types.  For edge cases (e.g. :class:`pandas.NaT`) it falls
    back to :func:`pandas.isna` when the library is available.
    """
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    try:
        return math.isnan(float(value))  # float('nan') or numpy nan
    except (TypeError, ValueError, OverflowError):
        pass
    try:
        from pandas import isna as _is_na

        return bool(_is_na(value))
    except ImportError:
        pass
    return False
