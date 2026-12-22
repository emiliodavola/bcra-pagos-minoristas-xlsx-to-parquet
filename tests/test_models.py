"""Tests for typed dataframe model validation."""

from __future__ import annotations

import pandas as pd
import polars as pl
import pytest
from pydantic import ValidationError

from bcra_pagos_minoristas.models import (
    NormalizedDataset,
    ParsedDataset,
    ParsingMetadata,
)


def _parsing_metadata() -> ParsingMetadata:
    """Build minimal parsing metadata for model validation tests."""
    return ParsingMetadata(
        sheet_names=["sheet"],
        row_counts={"sheet": 1},
        column_counts={"sheet": 1},
        inferred_types={"sheet": {}},
        header_row_index={"sheet": 0},
    )


@pytest.mark.parametrize(
    "frame",
    [
        pd.DataFrame({"a": [1]}),
        pl.DataFrame({"a": [1]}),
    ],
)
def test_models_accept_pandas_and_polars_sheets(frame: object) -> None:
    """Allow both pandas and Polars dataframes in parsed and normalized models."""
    parsed = ParsedDataset(sheets={"sheet": frame}, metadata=_parsing_metadata())
    normalized = NormalizedDataset(
        sheets={"sheet": frame},
        schema_={"sheet": {"a": "int64"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a"}},
        row_counts={"sheet": 1},
        dropped_rows={"sheet": 0},
    )

    assert parsed.sheets["sheet"] is frame
    assert normalized.sheets["sheet"] is frame


def test_models_reject_unsupported_sheet_types() -> None:
    """Reject non-dataframe sheet payloads at model validation time."""
    with pytest.raises(ValidationError):
        ParsedDataset(
            sheets={"sheet": [[1, 2]]},
            metadata=_parsing_metadata(),
        )

    with pytest.raises(ValidationError):
        NormalizedDataset(
            sheets={"sheet": [[1, 2]]},
            schema_={"sheet": {"a": "int64"}},  # type: ignore[call-arg]
            column_mapping={"sheet": {"a": "a"}},
            row_counts={"sheet": 1},
            dropped_rows={"sheet": 0},
        )
