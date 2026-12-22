"""Tests for dataset normalization rules."""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import polars as pl
import pytest

from bcra_pagos_minoristas.models import ParsedDataset, ParsingMetadata
from bcra_pagos_minoristas.normalization import normalize_dataset


def test_normalization_snake_case_and_uniqueness() -> None:
    """Normalize column names to snake_case and deduplicate them."""
    df = pd.DataFrame([[1, 2]], columns=["Crédito Total", "Crédito Total"])
    metadata = ParsingMetadata(
        sheet_names=["sheet"],
        row_counts={"sheet": 1},
        column_counts={"sheet": 2},
        inferred_types={"sheet": {"Crédito Total": "int64"}},
        header_row_index={"sheet": 0},
    )
    parsed = ParsedDataset(sheets={"sheet": df}, metadata=metadata)

    normalized = normalize_dataset(parsed)
    columns = list(normalized.sheets["sheet"].columns)

    assert columns[0] == "credito_total"
    assert columns[1] == "credito_total_2"


def test_normalization_uniqueness_handles_suffix_collisions() -> None:
    """Avoid duplicate normalized names when a suffix collides with a source name."""
    df = pd.DataFrame(
        [[1, 2, 3, 4]], columns=["Cantidad", "Cantidad", "Cantidad_2", "Cantidad"]
    )
    metadata = ParsingMetadata(
        sheet_names=["sheet"],
        row_counts={"sheet": 1},
        column_counts={"sheet": 4},
        inferred_types={"sheet": {"Cantidad": "int64"}},
        header_row_index={"sheet": 0},
    )
    parsed = ParsedDataset(sheets={"sheet": df}, metadata=metadata)

    normalized = normalize_dataset(parsed)
    columns = list(normalized.sheets["sheet"].columns)

    assert columns == ["cantidad", "cantidad_2", "cantidad_2_2", "cantidad_3"]
    assert normalized.sheets["sheet"].iloc[0].tolist() == [1, 2, 3, 4]


def test_normalization_uniqueness_handles_suffix_collisions_polars() -> None:
    """Handle suffix collisions for Polars inputs as well."""
    df = pl.DataFrame(
        {
            "Cantidad": [1],
            "Cantidad_2": [2],
            "CANTIDAD": [3],
        }
    )
    metadata = ParsingMetadata(
        sheet_names=["sheet"],
        row_counts={"sheet": 1},
        column_counts={"sheet": 3},
        inferred_types={"sheet": {"Cantidad": "int64"}},
        header_row_index={"sheet": 0},
    )
    parsed = ParsedDataset(sheets={"sheet": df}, metadata=metadata)

    normalized = normalize_dataset(parsed)
    columns = list(normalized.sheets["sheet"].columns)

    assert columns == ["cantidad", "cantidad_2", "cantidad_3"]


def test_normalization_adds_month_start_fecha_and_keeps_original() -> None:
    """Create canonical month-start fecha and keep fecha_original."""
    df = pd.DataFrame(
        {
            "Fecha": [
                pd.Timestamp("2024-05-17"),
                pd.Timestamp("2024-05-31"),
                pd.NaT,
            ],
            "Valor": [10, 20, None],
        }
    )
    metadata = ParsingMetadata(
        sheet_names=["sheet"],
        row_counts={"sheet": 3},
        column_counts={"sheet": 2},
        inferred_types={"sheet": {"Fecha": "datetime"}},
        header_row_index={"sheet": 0},
    )
    parsed = ParsedDataset(sheets={"sheet": df}, metadata=metadata)

    normalized = normalize_dataset(parsed)
    result = normalized.sheets["sheet"]

    assert list(result.columns) == ["fecha_original", "valor", "fecha"]
    assert result["fecha_original"].iloc[0] == pd.Timestamp("2024-05-17")
    assert result["fecha"].iloc[0] == pd.Timestamp("2024-05-01")
    assert result["fecha_original"].iloc[1] == pd.Timestamp("2024-05-31")
    assert result["fecha"].iloc[1] == pd.Timestamp("2024-05-01")
    assert len(result) == 2
    assert normalized.dropped_rows["sheet"] == 1


def test_normalization_applies_aliases() -> None:
    """Map configured aliases to their canonical column names."""
    df = pl.DataFrame({"Fecha Movimiento": [pd.Timestamp("2024-01-01")]})
    metadata = ParsingMetadata(
        sheet_names=["sheet"],
        row_counts={"sheet": 1},
        column_counts={"sheet": 1},
        inferred_types={"sheet": {"Fecha Movimiento": "datetime"}},
        header_row_index={"sheet": 0},
    )
    parsed = ParsedDataset(sheets={"sheet": df}, metadata=metadata)

    normalized = normalize_dataset(parsed, aliases={"fecha": ["Fecha Movimiento"]})

    assert list(normalized.sheets["sheet"].columns) == ["fecha_original", "fecha"]
    assert normalized.schema_report["sheet"]["aliases_used"] == [
        {"source": "Fecha Movimiento", "canonical": "fecha"}
    ]
    assert normalized.sheets["sheet"]["fecha_original"][0] == pd.Timestamp("2024-01-01")
    assert normalized.sheets["sheet"]["fecha"][0] == pd.Timestamp("2024-01-01")


def test_normalization_drops_trailing_blank_rows_without_fecha() -> None:
    """Drop trailing blank rows when no date column exists."""
    df = pl.DataFrame(
        {
            "concepto": ["pago", None],
            "monto": [100, None],
        }
    )
    metadata = ParsingMetadata(
        sheet_names=["sheet"],
        row_counts={"sheet": 2},
        column_counts={"sheet": 2},
        inferred_types={"sheet": {"concepto": "str", "monto": "int64"}},
        header_row_index={"sheet": 0},
    )
    parsed = ParsedDataset(sheets={"sheet": df}, metadata=metadata)

    normalized = normalize_dataset(parsed)
    result = normalized.sheets["sheet"]

    assert list(result.columns) == ["concepto", "monto"]
    assert len(result) == 1
    assert normalized.dropped_rows["sheet"] == 1


@pytest.mark.parametrize(
    "df",
    [
        pd.DataFrame({"fecha": ["2024-05-17"], "fecha_original": ["2024-05-17"]}),
        pl.DataFrame({"fecha": ["2024-05-17"], "fecha_original": ["2024-05-17"]}),
    ],
)
def test_normalization_rejects_ambiguous_date_columns(df) -> None:
    """Raise when both fecha and fecha_original already exist."""
    metadata = ParsingMetadata(
        sheet_names=["sheet"],
        row_counts={"sheet": 1},
        column_counts={"sheet": 2},
        inferred_types={"sheet": {"fecha": "str", "fecha_original": "str"}},
        header_row_index={"sheet": 0},
    )
    parsed = ParsedDataset(sheets={"sheet": df}, metadata=metadata)

    with pytest.raises(ValueError, match="Ambiguous date columns"):
        normalize_dataset(parsed)


def test_normalization_polars_date_dtype_creates_month_start_fecha() -> None:
    """Convert a Polars Date column and derive the month-start fecha."""
    df = pl.DataFrame(
        {
            "Fecha": pl.Series(
                [date(2024, 5, 17), date(2024, 5, 31)],
                dtype=pl.Date,
            ),
            "Valor": [10, 20],
        }
    )
    metadata = ParsingMetadata(
        sheet_names=["sheet"],
        row_counts={"sheet": 2},
        column_counts={"sheet": 2},
        inferred_types={"sheet": {"Fecha": "date"}},
        header_row_index={"sheet": 0},
    )
    parsed = ParsedDataset(sheets={"sheet": df}, metadata=metadata)

    normalized = normalize_dataset(parsed)
    result = normalized.sheets["sheet"]

    assert list(result.columns) == ["fecha_original", "valor", "fecha"]
    assert result["fecha_original"][0] == datetime(2024, 5, 17)
    assert result["fecha"][0] == datetime(2024, 5, 1)


def test_normalization_polars_utf8_dates_are_parsed() -> None:
    """Parse valid string dates and tolerate invalid values in Polars."""
    df = pl.DataFrame(
        {
            "Fecha": ["2024-05-17", "2024-05-31", "not-a-date"],
            "Valor": [10, 20, 30],
        }
    )
    metadata = ParsingMetadata(
        sheet_names=["sheet"],
        row_counts={"sheet": 3},
        column_counts={"sheet": 2},
        inferred_types={"sheet": {"Fecha": "str"}},
        header_row_index={"sheet": 0},
    )
    parsed = ParsedDataset(sheets={"sheet": df}, metadata=metadata)

    normalized = normalize_dataset(parsed)
    result = normalized.sheets["sheet"]

    assert result["fecha_original"][0] == datetime(2024, 5, 17)
    assert result["fecha"][0] == datetime(2024, 5, 1)
    assert result["fecha_original"][2] is None


def test_normalization_empty_pandas_dataframe_keeps_zero_dropped() -> None:
    """Keep an empty pandas dataframe empty without reporting dropped rows."""
    df = pd.DataFrame({"concepto": pd.Series([], dtype="object")})
    metadata = ParsingMetadata(
        sheet_names=["sheet"],
        row_counts={"sheet": 0},
        column_counts={"sheet": 1},
        inferred_types={"sheet": {"concepto": "object"}},
        header_row_index={"sheet": 0},
    )
    parsed = ParsedDataset(sheets={"sheet": df}, metadata=metadata)

    normalized = normalize_dataset(parsed)

    assert len(normalized.sheets["sheet"]) == 0
    assert normalized.dropped_rows["sheet"] == 0


def test_normalization_rejects_unsupported_dataframe_type() -> None:
    """Raise TypeError for a sheet that is not a pandas or Polars dataframe."""
    metadata = ParsingMetadata(
        sheet_names=["sheet"],
        row_counts={"sheet": 1},
        column_counts={"sheet": 1},
        inferred_types={"sheet": {}},
        header_row_index={"sheet": 0},
    )
    parsed = ParsedDataset(sheets={"sheet": [[1, 2]]}, metadata=metadata)

    with pytest.raises(TypeError, match="Unsupported dataframe type"):
        normalize_dataset(parsed)


def test_normalization_drops_footnote_and_coerces_numeric_strings_polars() -> None:
    """Drop a trailing footnote row and coerce its affected numeric strings."""
    df = pl.DataFrame(
        {
            "Fecha": [datetime(2024, 5, 17), datetime(2024, 5, 31), None],
            "Cantidad": ["100", "200", "* Nota al pie"],
        }
    )
    metadata = ParsingMetadata(
        sheet_names=["sheet"],
        row_counts={"sheet": 3},
        column_counts={"sheet": 2},
        inferred_types={"sheet": {"Fecha": "datetime", "Cantidad": "str"}},
        header_row_index={"sheet": 0},
    )
    parsed = ParsedDataset(sheets={"sheet": df}, metadata=metadata)

    normalized = normalize_dataset(parsed)
    result = normalized.sheets["sheet"]

    assert list(result.columns) == ["fecha_original", "cantidad", "fecha"]
    assert len(result) == 2
    assert result["cantidad"].dtype == pl.Int64
    assert result["cantidad"].to_list() == [100, 200]
    assert normalized.dropped_rows["sheet"] == 1


def test_normalization_drops_footnote_and_coerces_numeric_strings_pandas() -> None:
    """Drop a trailing footnote row and coerce numeric strings with pandas."""
    df = pd.DataFrame(
        {
            "Fecha": [
                pd.Timestamp("2024-05-17"),
                pd.Timestamp("2024-05-31"),
                None,
            ],
            "Cantidad": ["100", "200", "* Nota al pie"],
        }
    )
    metadata = ParsingMetadata(
        sheet_names=["sheet"],
        row_counts={"sheet": 3},
        column_counts={"sheet": 2},
        inferred_types={"sheet": {"Fecha": "datetime", "Cantidad": "str"}},
        header_row_index={"sheet": 0},
    )
    parsed = ParsedDataset(sheets={"sheet": df}, metadata=metadata)

    normalized = normalize_dataset(parsed)
    result = normalized.sheets["sheet"]

    assert len(result) == 2
    assert pd.api.types.is_integer_dtype(result["cantidad"])
    assert result["cantidad"].tolist() == [100, 200]
    assert normalized.dropped_rows["sheet"] == 1


def test_normalization_keeps_trailing_numeric_row_without_date_polars() -> None:
    """Do not drop a trailing row whose lone value is numeric."""
    df = pl.DataFrame(
        {
            "Fecha": [datetime(2024, 5, 17), None],
            "Cantidad": ["100", "200"],
        }
    )
    metadata = ParsingMetadata(
        sheet_names=["sheet"],
        row_counts={"sheet": 2},
        column_counts={"sheet": 2},
        inferred_types={"sheet": {"Fecha": "datetime", "Cantidad": "str"}},
        header_row_index={"sheet": 0},
    )
    parsed = ParsedDataset(sheets={"sheet": df}, metadata=metadata)

    normalized = normalize_dataset(parsed)

    assert len(normalized.sheets["sheet"]) == 2
    assert normalized.dropped_rows["sheet"] == 0
