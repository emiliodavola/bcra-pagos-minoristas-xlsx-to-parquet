"""Workbook parsing with multi-row header detection and dataframe conversion."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

import pandas as pd
import polars as pl
import pyarrow as pa

from .logging_utils import get_logger, log_event
from .models import ParsedDataset, ParsingMetadata
from .utils import is_blank

_LOGGER = get_logger(__name__)


def parse_workbook(
    path: Path,
    *,
    engine: Literal["polars", "pandas"] = "polars",
    sheet_names: list[str] | None = None,
) -> ParsedDataset:
    """Parse every requested sheet from an Excel workbook.

    Args:
        path: Path to the XLSX workbook.
        engine: Output dataframe engine, ``polars`` or ``pandas``.
        sheet_names: Optional subset of sheet names to parse.

    Returns:
        The parsed sheets together with structural parsing metadata.

    Raises:
        ValueError: If an unsupported parser engine is requested.
    """
    sheets: dict[str, pl.DataFrame | pd.DataFrame] = {}
    row_counts: dict[str, int] = {}
    column_counts: dict[str, int] = {}
    inferred_types: dict[str, dict[str, str]] = {}
    header_row_index: dict[str, int] = {}

    with pd.ExcelFile(path) as excel:
        target_sheets = sheet_names or excel.sheet_names
        for sheet in target_sheets:
            raw = pd.read_excel(excel, sheet_name=sheet, header=None, dtype=object)
            header_idx = _find_header_row(raw)
            header_row_index[sheet] = header_idx
            headers, data_start = _extract_headers(raw, header_idx)
            headers = _ensure_unique_headers(headers)
            data = raw.iloc[data_start:].copy()
            data.columns = headers
            for column in data.columns:
                if data[column].dtype == object:
                    data[column] = data[column].map(_blank_string_to_na)
            data = data.infer_objects(copy=False)
            data, _ = _drop_trailing_sparse_rows(data)
            data = data.dropna(axis=1, how="all")
            data = data.dropna(how="all")
            data = data.reset_index(drop=True)

            if engine == "polars":
                dataframe = _to_polars(data)
                inferred_types[sheet] = {k: str(v) for k, v in dataframe.schema.items()}
            elif engine == "pandas":
                dataframe = data
                inferred_types[sheet] = {k: str(v) for k, v in dataframe.dtypes.items()}
            else:
                raise ValueError(f"Unsupported parser engine: {engine}")

            sheets[sheet] = dataframe
            row_counts[sheet] = len(dataframe)
            column_counts[sheet] = len(dataframe.columns)

    metadata = ParsingMetadata(
        sheet_names=list(sheets.keys()),
        row_counts=row_counts,
        column_counts=column_counts,
        inferred_types=inferred_types,
        header_row_index=header_row_index,
    )
    log_event(
        _LOGGER,
        "parser.completed",
        path=str(path),
        engine=engine,
        sheet_count=len(sheets),
    )
    return ParsedDataset(sheets=sheets, metadata=metadata)


def _find_header_row(df: pd.DataFrame) -> int:
    """Return the index of the first non-empty row.

    Args:
        df: Raw worksheet dataframe.

    Returns:
        Zero-based header row index, or zero when no row has data.
    """
    for index, row in df.iterrows():
        non_empty = row.dropna()
        if not non_empty.empty:
            return int(index)
    return 0


def _extract_headers(raw: pd.DataFrame, header_idx: int) -> tuple[list[str], int]:
    """Extract header labels and the first data row index.

    Args:
        raw: Raw worksheet dataframe.
        header_idx: Candidate header row index.

    Returns:
        Combined headers and the next data row index.
    """
    header_rows: list[pd.Series] = []
    max_depth = 3
    for offset in range(max_depth):
        row_index = header_idx + offset
        if row_index >= len(raw):
            break
        row = raw.iloc[row_index]
        if offset == 0:
            header_rows.append(row)
            continue
        if _row_is_header(row):
            header_rows.append(row)
        else:
            break

    headers = _build_combined_headers(header_rows)
    return headers, header_idx + len(header_rows)


def _row_is_header(row: pd.Series) -> bool:
    """Return whether a row looks like a header row.

    Args:
        row: Candidate header row.

    Returns:
        True when the row has values and none are data-like.
    """
    values = [
        value
        for value in row.tolist()
        if value is not None and not (isinstance(value, float) and pd.isna(value))
    ]
    if not values:
        return False
    return not any(_is_data_like_value(value) for value in values)


def _build_combined_headers(rows: list[pd.Series]) -> list[str]:
    """Combine multiple header rows into single column labels.

    Args:
        rows: Header rows from top to bottom.

    Returns:
        Combined column names, using ``column_N`` for empty labels.
    """
    if not rows:
        return []
    filled_rows: list[list[str | None]] = []
    for row in rows:
        filled: list[str | None] = []
        last_value: str | None = None
        for cell in row.tolist():
            value = _normalize_header_cell(cell)
            if value:
                last_value = value
            filled.append(last_value)
        filled_rows.append(filled)

    column_count = max(len(row) for row in filled_rows)
    headers: list[str] = []
    for idx in range(column_count):
        parts: list[str] = []
        for row in filled_rows:
            if idx >= len(row):
                continue
            part = row[idx]
            if part and (not parts or part != parts[-1]):
                parts.append(part)
        if parts:
            headers.append(" ".join(parts))
        else:
            headers.append(f"column_{idx}")
    return headers


def _ensure_unique_headers(headers: list[str]) -> list[str]:
    """Append numeric suffixes to duplicate header names.

    Args:
        headers: Header labels in column order.

    Returns:
        Unique header labels.
    """
    seen: dict[str, int] = {}
    unique: list[str] = []
    for header in headers:
        count = seen.get(header, 0) + 1
        seen[header] = count
        if count == 1:
            unique.append(header)
        else:
            unique.append(f"{header}_{count}")
    return unique


def _normalize_header_cell(value: object) -> str | None:
    """Convert a header cell to trimmed text or ``None`` when blank.

    Args:
        value: Raw header cell value.

    Returns:
        Trimmed header text, or ``None`` for empty cells.
    """
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value).strip()
    return text or None


def _blank_string_to_na(value: object) -> object:
    """Convert whitespace-only strings to ``pd.NA``.

    Args:
        value: Cell value to inspect.

    Returns:
        ``pd.NA`` for blank strings, otherwise the original value.
    """
    if isinstance(value, str) and not value.strip():
        return pd.NA
    return value


def _drop_trailing_sparse_rows(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Remove trailing sparse rows from a worksheet.

    Single-column sheets are left untouched because every row has at most one
    populated cell. In multi-column sheets, a trailing row is dropped only when
    it is completely blank or its lone value sits in a column with no other
    values in the preceding rows.

    Args:
        df: Worksheet dataframe.

    Returns:
        Trimmed dataframe and the number of dropped rows.
    """
    if df.empty or len(df.columns) <= 1:
        return df, 0
    trimmed = df.copy()
    dropped = 0
    while not trimmed.empty and _row_is_sparse_noise(trimmed):
        trimmed = trimmed.iloc[:-1].copy()
        dropped += 1
    return trimmed, dropped


def _to_polars(data: pd.DataFrame) -> pl.DataFrame:
    """Convert a pandas dataframe to Polars, coercing object columns on failure.

    Args:
        data: Source pandas dataframe.

    Returns:
        Equivalent Polars dataframe.

    Raises:
        ValueError: If conversion still fails after column coercion.
    """
    try:
        return pl.from_pandas(data, include_index=False)
    except (pa.ArrowTypeError, TypeError, ValueError):
        coerced = _coerce_object_columns(data)
        try:
            return pl.from_pandas(coerced, include_index=False)
        except Exception as exc:  # pragma: no cover - fallback protection
            raise ValueError(
                "Unable to convert sheet to Polars. Try parser.engine = 'pandas'."
            ) from exc


def _coerce_object_columns(data: pd.DataFrame) -> pd.DataFrame:
    """Coerce every object-typed column to a more specific dtype.

    Args:
        data: Source pandas dataframe.

    Returns:
        Dataframe with object columns coerced where possible.
    """
    coerced = data.copy()
    for idx, _ in enumerate(coerced.columns):
        series = coerced.iloc[:, idx]
        if series.dtype != object:
            continue
        coerced.iloc[:, idx] = _coerce_object_series(series)
    return coerced


def _coerce_object_series(series: pd.Series) -> pd.Series:
    """Coerce a single object series to the best matching dtype.

    Args:
        series: Series to coerce.

    Returns:
        Coerced series.
    """
    non_null = series.dropna()
    if non_null.empty:
        return series
    if all(isinstance(value, (datetime, date, pd.Timestamp)) for value in non_null):
        return pd.to_datetime(series, errors="coerce")
    if all(isinstance(value, (int, float, bool)) for value in non_null):
        return pd.to_numeric(series, errors="coerce")
    if all(isinstance(value, str) for value in non_null):
        return series
    return series.map(_stringify_value)


def _stringify_value(value: object) -> str | None:
    """Convert a cell value to text, mapping missing values to ``None``.

    Args:
        value: Value to stringify.

    Returns:
        String representation, or ``None`` for missing values.
    """
    if value is None:
        return None
    try:
        is_missing = bool(pd.isna(value))
    except (TypeError, ValueError):
        is_missing = False
    if is_missing:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _row_is_sparse_noise(df: pd.DataFrame) -> bool:
    """Return whether the last row is trailing sparse noise.

    Args:
        df: Non-empty worksheet dataframe whose last row is inspected.

    Returns:
        True when the last row is blank, or has a single value in a column
        that has no values in the preceding rows.
    """
    row = df.iloc[-1]
    non_blank_positions: list[int] = [
        position for position, value in enumerate(row.tolist()) if not is_blank(value)
    ]
    if not non_blank_positions:
        return True
    if len(non_blank_positions) > 1:
        return False
    column_values = df.iloc[:-1, non_blank_positions[0]]
    return all(is_blank(value) for value in column_values)


def _is_data_like_value(value: Any) -> bool:
    """Return whether a value looks like table data rather than a label.

    Args:
        value: Cell value to classify.

    Returns:
        True for dates and numbers, excluding booleans.
    """
    if isinstance(value, (datetime, date, pd.Timestamp)):
        return True
    if isinstance(value, bool):
        return False
    return isinstance(value, (int, float))
