"""Normalization of parsed workbook sheets into analytics-ready tables."""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from typing import Any

import pandas as pd
import polars as pl

from .logging_utils import get_logger, log_event
from .models import DataFrame, NormalizedDataset, ParsedDataset
from .utils import is_blank, unique_names

_LOGGER = get_logger(__name__)
_DATE_SOURCE_COLUMN = "fecha"
_DATE_ORIGINAL_COLUMN = "fecha_original"


def normalize_dataset(
    parsed: ParsedDataset,
    *,
    aliases: dict[str, list[str]] | None = None,
) -> NormalizedDataset:
    """Normalize every sheet in a parsed dataset.

    Args:
        parsed: Parsed workbook containing source dataframes.
        aliases: Optional mapping of canonical names to source column aliases.

    Returns:
        The normalized dataset with schema, mapping and row-count metadata.

    Raises:
        TypeError: If a sheet contains an unsupported dataframe type.
        ValueError: If a sheet has ambiguous ``fecha``/``fecha_original`` columns.
    """
    normalized_sheets: dict[str, DataFrame] = {}
    schema: dict[str, dict[str, str]] = {}
    column_mapping: dict[str, dict[str, str]] = {}
    row_counts: dict[str, int] = {}
    dropped_rows: dict[str, int] = {}
    schema_report: dict[str, dict[str, Any]] = {}

    for sheet, dataframe in parsed.sheets.items():
        if isinstance(dataframe, pl.DataFrame):
            normalized, mapping, report, dropped = _normalize_polars(
                dataframe, aliases=aliases
            )
            schema[sheet] = {k: str(v) for k, v in normalized.schema.items()}
        elif isinstance(dataframe, pd.DataFrame):
            normalized, mapping, report, dropped = _normalize_pandas(
                dataframe, aliases=aliases
            )
            schema[sheet] = {k: str(v) for k, v in normalized.dtypes.items()}
        else:
            raise TypeError("Unsupported dataframe type for normalization.")

        normalized_sheets[sheet] = normalized
        column_mapping[sheet] = mapping
        row_counts[sheet] = len(normalized)
        dropped_rows[sheet] = dropped
        schema_report[sheet] = report

    result = NormalizedDataset(
        sheets=normalized_sheets,
        schema=schema,
        column_mapping=column_mapping,
        row_counts=row_counts,
        dropped_rows=dropped_rows,
        schema_report=schema_report,
    )
    log_event(_LOGGER, "normalization.completed", sheet_count=len(normalized_sheets))
    return result


def _normalize_pandas(
    df: pd.DataFrame,
    *,
    aliases: dict[str, list[str]] | None = None,
) -> tuple[pd.DataFrame, dict[str, str], dict[str, Any], int]:
    """Normalize a pandas dataframe.

    Args:
        df: Source dataframe.
        aliases: Optional alias configuration.

    Returns:
        Normalized dataframe, column mapping, schema report and dropped row count.
    """
    new_columns, mapping, report = _build_column_mapping(
        list(df.columns), aliases=aliases
    )
    renamed = df.copy()
    renamed.columns = new_columns
    renamed = renamed.convert_dtypes()
    renamed = renamed.replace(r"^\s*$", pd.NA, regex=True)
    renamed, dropped_rows = _drop_trailing_blank_rows_pandas(renamed)
    renamed, footnote_dropped, footnote_columns = _drop_trailing_footnote_rows_pandas(
        renamed
    )
    renamed = _coerce_numeric_string_columns_pandas(renamed, footnote_columns)
    dropped_rows += footnote_dropped

    renamed, mapping = _normalize_fecha_pandas(renamed, mapping)
    report["schema"] = {k: str(v) for k, v in renamed.dtypes.items()}
    report["date_columns"] = {
        "source": (
            _DATE_SOURCE_COLUMN if _DATE_SOURCE_COLUMN in renamed.columns else None
        ),
        "original": (
            _DATE_ORIGINAL_COLUMN if _DATE_ORIGINAL_COLUMN in renamed.columns else None
        ),
    }
    report["dropped_trailing_rows"] = dropped_rows
    return renamed, mapping, report, dropped_rows


def _normalize_polars(
    df: pl.DataFrame,
    *,
    aliases: dict[str, list[str]] | None = None,
) -> tuple[pl.DataFrame, dict[str, str], dict[str, Any], int]:
    """Normalize a Polars dataframe.

    Args:
        df: Source dataframe.
        aliases: Optional alias configuration.

    Returns:
        Normalized dataframe, column mapping, schema report and dropped row count.
    """
    new_columns, mapping, report = _build_column_mapping(df.columns, aliases=aliases)
    renamed = df.clone()
    renamed.columns = new_columns
    renamed, dropped_rows = _drop_trailing_blank_rows_polars(renamed)
    renamed, footnote_dropped, footnote_columns = _drop_trailing_footnote_rows_polars(
        renamed
    )
    renamed = _coerce_numeric_string_columns_polars(renamed, footnote_columns)
    dropped_rows += footnote_dropped
    renamed, mapping = _normalize_fecha_polars(renamed, mapping)
    report["schema"] = {k: str(v) for k, v in renamed.schema.items()}
    report["date_columns"] = {
        "source": (
            _DATE_SOURCE_COLUMN if _DATE_SOURCE_COLUMN in renamed.columns else None
        ),
        "original": (
            _DATE_ORIGINAL_COLUMN if _DATE_ORIGINAL_COLUMN in renamed.columns else None
        ),
    }
    report["dropped_trailing_rows"] = dropped_rows
    return renamed, mapping, report, dropped_rows


def _build_column_mapping(
    columns: list[str],
    *,
    aliases: dict[str, list[str]] | None = None,
) -> tuple[list[str], dict[str, str], dict[str, Any]]:
    """Build normalized column names, mapping and schema report.

    Args:
        columns: Original column names.
        aliases: Optional alias configuration.

    Returns:
        Unique canonical columns, original-to-canonical mapping and schema report.
    """
    alias_lookup = _build_alias_lookup(aliases or {})
    normalized = [_snake_case(str(name)) for name in columns]
    resolved: list[str] = []
    aliases_used: list[dict[str, str]] = []
    for original_name, normalized_name in zip(columns, normalized, strict=True):
        canonical = alias_lookup.get(normalized_name, normalized_name)
        resolved.append(canonical)
        if canonical != normalized_name:
            aliases_used.append({"source": str(original_name), "canonical": canonical})
    unique = _ensure_unique(resolved)
    mapping: dict[str, str] = {}
    counts: dict[str, int] = {}
    for original, new_name in zip(columns, unique, strict=True):
        count = counts.get(original, 0) + 1
        counts[original] = count
        key = original if count == 1 else f"{original}__{count}"
        mapping[key] = new_name
    report = {
        "raw_columns": [str(name) for name in columns],
        "normalized_columns": normalized,
        "canonical_columns": resolved,
        "aliases_used": aliases_used,
        "schema_fingerprint": _schema_fingerprint(unique),
    }
    return unique, mapping, report


def _build_alias_lookup(aliases: dict[str, list[str]]) -> dict[str, str]:
    """Build a lookup from normalized aliases to canonical column names.

    Args:
        aliases: Mapping of canonical names to alias lists.

    Returns:
        Lookup from snake_case alias to canonical snake_case name.
    """
    lookup: dict[str, str] = {}
    for canonical, values in aliases.items():
        canonical_name = _snake_case(canonical)
        lookup[canonical_name] = canonical_name
        for alias in values:
            lookup[_snake_case(alias)] = canonical_name
    return lookup


def _schema_fingerprint(columns: list[str]) -> str:
    """Return a short SHA-256 fingerprint for an ordered column list.

    Args:
        columns: Column names that define the schema.

    Returns:
        First 12 hex characters of the schema hash.
    """
    payload = json.dumps(columns, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def _snake_case(name: str) -> str:
    """Convert a column name to lowercase ASCII snake_case.

    Args:
        name: Original column name.

    Returns:
        Normalized column name, defaulting to ``column`` when empty.
    """
    normalized = unicodedata.normalize("NFKD", name)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^A-Za-z0-9]+", "_", ascii_text.strip().lower())
    value = re.sub(r"_+", "_", value).strip("_")
    return value or "column"


def _ensure_unique(values: list[str]) -> list[str]:
    """Append numeric suffixes to make column names unique.

    Args:
        values: Candidate column names.

    Returns:
        Unique column names preserving original order.
    """
    return unique_names(values)


def _normalize_fecha_pandas(
    df: pd.DataFrame, mapping: dict[str, str]
) -> tuple[pd.DataFrame, dict[str, str]]:
    """Create ``fecha_original`` and month-start ``fecha`` columns for pandas.

    Args:
        df: Normalized dataframe.
        mapping: Column mapping to update.

    Returns:
        Updated dataframe and mapping.

    Raises:
        ValueError: If both ``fecha`` and ``fecha_original`` already exist.
    """
    if (
        _DATE_SOURCE_COLUMN not in df.columns
        and _DATE_ORIGINAL_COLUMN not in df.columns
    ):
        return df, mapping
    if _DATE_SOURCE_COLUMN in df.columns and _DATE_ORIGINAL_COLUMN in df.columns:
        raise ValueError(
            "Ambiguous date columns: fecha and fecha_original already exist."
        )

    frame = df.copy()
    if _DATE_SOURCE_COLUMN in frame.columns:
        frame = frame.rename(columns={_DATE_SOURCE_COLUMN: _DATE_ORIGINAL_COLUMN})
        mapping = {
            raw: (
                _DATE_ORIGINAL_COLUMN
                if normalized == _DATE_SOURCE_COLUMN
                else normalized
            )
            for raw, normalized in mapping.items()
        }

    original = pd.to_datetime(frame[_DATE_ORIGINAL_COLUMN], errors="coerce", utc=True)
    original = original.dt.tz_convert(None)
    frame[_DATE_ORIGINAL_COLUMN] = original
    frame[_DATE_SOURCE_COLUMN] = original.dt.to_period("M").dt.to_timestamp()
    mapping.setdefault(_DATE_SOURCE_COLUMN, _DATE_SOURCE_COLUMN)
    if _DATE_ORIGINAL_COLUMN not in mapping.values():
        mapping[_DATE_ORIGINAL_COLUMN] = _DATE_ORIGINAL_COLUMN
    return frame, mapping


def _normalize_fecha_polars(
    df: pl.DataFrame, mapping: dict[str, str]
) -> tuple[pl.DataFrame, dict[str, str]]:
    """Create ``fecha_original`` and month-start ``fecha`` columns for Polars.

    Args:
        df: Normalized dataframe.
        mapping: Column mapping to update.

    Returns:
        Updated dataframe and mapping.

    Raises:
        ValueError: If both ``fecha`` and ``fecha_original`` already exist.
    """
    if (
        _DATE_SOURCE_COLUMN not in df.columns
        and _DATE_ORIGINAL_COLUMN not in df.columns
    ):
        return df, mapping
    if _DATE_SOURCE_COLUMN in df.columns and _DATE_ORIGINAL_COLUMN in df.columns:
        raise ValueError(
            "Ambiguous date columns: fecha and fecha_original already exist."
        )

    frame = df.clone()
    if _DATE_SOURCE_COLUMN in frame.columns:
        frame = frame.rename({_DATE_SOURCE_COLUMN: _DATE_ORIGINAL_COLUMN})
        mapping = {
            raw: (
                _DATE_ORIGINAL_COLUMN
                if normalized == _DATE_SOURCE_COLUMN
                else normalized
            )
            for raw, normalized in mapping.items()
        }

    frame = _ensure_polars_datetime(frame, _DATE_ORIGINAL_COLUMN)
    frame = frame.with_columns(
        pl.col(_DATE_ORIGINAL_COLUMN).dt.truncate("1mo").alias(_DATE_SOURCE_COLUMN)
    )
    mapping.setdefault(_DATE_SOURCE_COLUMN, _DATE_SOURCE_COLUMN)
    if _DATE_ORIGINAL_COLUMN not in mapping.values():
        mapping[_DATE_ORIGINAL_COLUMN] = _DATE_ORIGINAL_COLUMN
    return frame, mapping


def _ensure_polars_datetime(df: pl.DataFrame, column: str) -> pl.DataFrame:
    """Ensure a Polars column is cast to a datetime dtype.

    Args:
        df: Source dataframe.
        column: Column name to normalize.

    Returns:
        Dataframe with the column in ``pl.Datetime`` when possible.
    """
    dtype = df.schema.get(column)
    if dtype is None:
        return df
    if dtype == pl.Datetime:
        return df
    if dtype == pl.Date:
        return df.with_columns(pl.col(column).cast(pl.Datetime).alias(column))
    if dtype == pl.Utf8:
        return df.with_columns(
            pl.col(column).str.strptime(pl.Datetime, strict=False).alias(column)
        )
    return df.with_columns(pl.col(column).cast(pl.Datetime, strict=False).alias(column))


def _drop_trailing_blank_rows_pandas(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Remove trailing blank rows from a pandas dataframe.

    Args:
        df: Source dataframe.

    Returns:
        Trimmed dataframe and the number of dropped rows.
    """
    if df.empty:
        return df, 0
    trimmed = df.copy()
    dropped = 0
    while not trimmed.empty and _row_is_blank_pandas(trimmed.iloc[-1]):
        trimmed = trimmed.iloc[:-1].copy()
        dropped += 1
    return trimmed, dropped


def _drop_trailing_blank_rows_polars(df: pl.DataFrame) -> tuple[pl.DataFrame, int]:
    """Remove trailing blank rows from a Polars dataframe.

    Args:
        df: Source dataframe.

    Returns:
        Trimmed dataframe and the number of dropped rows.
    """
    if df.is_empty():
        return df, 0
    trimmed = df.clone()
    dropped = 0
    while not trimmed.is_empty() and _row_is_blank_polars(trimmed.row(-1, named=True)):
        trimmed = trimmed.head(trimmed.height - 1)
        dropped += 1
    return trimmed, dropped


def _row_is_blank_pandas(row: pd.Series) -> bool:
    """Return whether every value in a pandas row is blank.

    Args:
        row: Row values to inspect.

    Returns:
        True when all values are blank.
    """
    return all(is_blank(value) for value in row)


def _row_is_blank_polars(row: dict[str, Any]) -> bool:
    """Return whether every value in a Polars row is blank.

    Args:
        row: Row values keyed by column name.

    Returns:
        True when all values are blank.
    """
    return all(is_blank(value) for value in row.values())


def _parse_numeric_text(value: str) -> int | float | None:
    """Parse a numeric string into an int or float when possible.

    Args:
        value: String value to parse.

    Returns:
        Parsed integer or float, or ``None`` when not numeric.
    """
    text = value.strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        pass
    try:
        number = float(text.replace(",", "."))
    except ValueError:
        return None
    if math.isfinite(number):
        return number
    return None


def _footnote_column(
    row_values: dict[str, Any],
    date_columns: set[str],
) -> str | None:
    """Return the column holding a trailing footnote note, if any.

    A footnote row has no date value, exactly one populated cell, and that
    cell is non-numeric text.

    Args:
        row_values: Last row values keyed by column name.
        date_columns: Normalized date column names present in the sheet.

    Returns:
        The footnote column name, or ``None`` when the row is not a footnote.
    """
    if not date_columns:
        return None
    for date_column in date_columns:
        if not is_blank(row_values.get(date_column)):
            return None
    populated: list[tuple[str, Any]] = [
        (column, value) for column, value in row_values.items() if not is_blank(value)
    ]
    if len(populated) != 1:
        return None
    column, value = populated[0]
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or _parse_numeric_text(text) is not None:
        return None
    return column


def _numeric_kind(values: list[Any]) -> str | None:
    """Return ``int`` or ``float`` when all non-blank values are numeric strings.

    Args:
        values: Column values to inspect.

    Returns:
        ``"int"`` for integer strings, ``"float"`` when decimals are present,
        or ``None`` when values are not all numeric strings.
    """
    non_blank: list[Any] = [value for value in values if not is_blank(value)]
    if not non_blank:
        return None
    kind: str = "int"
    for value in non_blank:
        if not isinstance(value, str):
            return None
        parsed = _parse_numeric_text(value)
        if parsed is None:
            return None
        if isinstance(parsed, float):
            kind = "float"
    return kind


def _drop_trailing_footnote_rows_pandas(
    df: pd.DataFrame,
) -> tuple[pd.DataFrame, int, set[str]]:
    """Drop trailing footnote rows from a pandas dataframe.

    Args:
        df: Normalized column names but not yet date-normalized dataframe.

    Returns:
        Trimmed dataframe, dropped row count and affected footnote columns.
    """
    date_columns: set[str] = {
        column
        for column in (_DATE_SOURCE_COLUMN, _DATE_ORIGINAL_COLUMN)
        if column in df.columns
    }
    trimmed = df.copy()
    dropped = 0
    footnote_columns: set[str] = set()
    while not trimmed.empty:
        row_values: dict[str, Any] = trimmed.iloc[-1].to_dict()
        column = _footnote_column(row_values, date_columns)
        if column is None:
            break
        footnote_columns.add(column)
        trimmed = trimmed.iloc[:-1].copy()
        dropped += 1
    return trimmed, dropped, footnote_columns


def _drop_trailing_footnote_rows_polars(
    df: pl.DataFrame,
) -> tuple[pl.DataFrame, int, set[str]]:
    """Drop trailing footnote rows from a Polars dataframe.

    Args:
        df: Normalized column names but not yet date-normalized dataframe.

    Returns:
        Trimmed dataframe, dropped row count and affected footnote columns.
    """
    date_columns: set[str] = {
        column
        for column in (_DATE_SOURCE_COLUMN, _DATE_ORIGINAL_COLUMN)
        if column in df.columns
    }
    trimmed = df.clone()
    dropped = 0
    footnote_columns: set[str] = set()
    while not trimmed.is_empty():
        row_values: dict[str, Any] = trimmed.row(-1, named=True)
        column = _footnote_column(row_values, date_columns)
        if column is None:
            break
        footnote_columns.add(column)
        trimmed = trimmed.head(trimmed.height - 1)
        dropped += 1
    return trimmed, dropped, footnote_columns


def _coerce_numeric_string_columns_pandas(
    df: pd.DataFrame,
    columns: set[str],
) -> pd.DataFrame:
    """Coerce footnote-affected pandas string columns to numeric dtypes.

    Args:
        df: Dataframe after trailing footnote rows were removed.
        columns: Column names that contained footnote text.

    Returns:
        Dataframe with numeric string columns coerced where safe.
    """
    result = df.copy()
    for column in columns:
        if column not in result.columns:
            continue
        values: list[Any] = result[column].tolist()
        if _numeric_kind(values) is None:
            continue
        result[column] = pd.to_numeric(result[column], errors="coerce")
    return result


def _coerce_numeric_string_columns_polars(
    df: pl.DataFrame,
    columns: set[str],
) -> pl.DataFrame:
    """Coerce footnote-affected Polars string columns to numeric dtypes.

    Args:
        df: Dataframe after trailing footnote rows were removed.
        columns: Column names that contained footnote text.

    Returns:
        Dataframe with numeric string columns coerced where safe.
    """
    result = df.clone()
    for column in columns:
        if column not in result.columns:
            continue
        values: list[Any] = result[column].to_list()
        kind = _numeric_kind(values)
        if kind is None:
            continue
        dtype = pl.Int64 if kind == "int" else pl.Float64
        result = result.with_columns(
            pl.col(column).str.strip_chars().cast(dtype, strict=False).alias(column)
        )
    return result
