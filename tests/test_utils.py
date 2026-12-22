"""Tests for shared utility helpers."""

from __future__ import annotations

import math
from decimal import Decimal

import pandas as pd
import pytest

from bcra_pagos_minoristas.utils import is_blank


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "   ",
        "\t\n",
        float("nan"),
        math.nan,
        Decimal("NaN"),
        pd.NA,
        pd.NaT,
    ],
)
def test_is_blank_returns_true_for_blank_and_missing_values(value: object) -> None:
    """Treat empty text, None, NaN, NA and NaT as blank."""
    assert is_blank(value) is True


@pytest.mark.parametrize(
    "value",
    [
        "text",
        0,
        -1,
        1.5,
        float("inf"),
        float("-inf"),
        True,
        False,
        Decimal("1.5"),
        pd.Timestamp("2024-05-17"),
    ],
)
def test_is_blank_returns_false_for_present_values(value: object) -> None:
    """Preserve real values, numbers, booleans and dates as non-blank."""
    assert is_blank(value) is False
