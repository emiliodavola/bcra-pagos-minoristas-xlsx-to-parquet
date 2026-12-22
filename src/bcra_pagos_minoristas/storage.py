"""Storage backends for normalized datasets in Parquet or Delta Lake format."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from pathlib import Path

import pandas as pd
import polars as pl
import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from .logging_utils import get_logger, log_event
from .models import DataFrame, NormalizedDataset, StorageRequest, StorageResult

_LOGGER = get_logger(__name__)


def store_dataset(request: StorageRequest) -> StorageResult:
    """Persist every normalized sheet contained in a storage request.

    Args:
        request: Storage request with dataset, format, target path and mode.

    Returns:
        Paths, format and row counts for the stored sheets.

    Raises:
        ValueError: If the requested storage format is unsupported.
    """
    paths: dict[str, Path] = {}
    row_counts: dict[str, int] = {}

    request.output_path.mkdir(parents=True, exist_ok=True)

    for sheet, dataframe in request.dataset.sheets.items():
        sheet_path = (
            request.output_path
            / _safe_name(sheet)
            / _schema_snapshot_name(request.dataset, sheet)
        )
        if request.format == "parquet":
            if request.mode == "overwrite" and sheet_path.exists():
                shutil.rmtree(sheet_path)
            sheet_path.mkdir(parents=True, exist_ok=True)
            _write_parquet(
                dataframe, sheet_path, request.partition_by or [], request.mode
            )
        elif request.format == "delta":
            _write_delta(
                dataframe, sheet_path, request.partition_by or [], request.mode
            )
        else:
            raise ValueError(f"Unsupported storage format: {request.format}")

        manifest_path = (
            request.output_path
            / "_manifests"
            / _safe_name(sheet)
            / _schema_snapshot_name(request.dataset, sheet)
            / "manifest.json"
        )
        _write_manifest(request, sheet, manifest_path)
        paths[sheet] = sheet_path
        row_counts[sheet] = len(dataframe)

    result = StorageResult(paths=paths, format=request.format, row_counts=row_counts)
    log_event(
        _LOGGER,
        "storage.completed",
        format=request.format,
        sheet_count=len(paths),
    )
    return result


def _write_parquet(
    dataframe: DataFrame,
    path: Path,
    partition_by: list[str],
    mode: str,
) -> None:
    """Write a dataframe as Parquet, optionally partitioned.

    In append mode rows previously stored for the same ``source_url`` are
    replaced instead of duplicated, making repeated ingestion idempotent.

    Args:
        dataframe: Polars or pandas dataframe to persist.
        path: Destination dataset directory.
        partition_by: Column names used for hive partitioning.
        mode: Storage mode (``append`` or ``overwrite``).
    """
    table = _to_arrow_table(dataframe)
    if mode == "append":
        existing = _read_existing_table(path)
        combined = table if existing is None else _replace_sources(existing, table)
        _write_parquet_atomic(combined, path, partition_by)
    elif partition_by:
        pq.write_to_dataset(
            table,
            root_path=str(path),
            partition_cols=partition_by,
            compression="snappy",
        )
    else:
        file_path = path / "data.parquet"
        pq.write_table(table, file_path, compression="snappy")


def _read_existing_table(path: Path) -> pa.Table | None:
    """Read an existing Parquet dataset, ignoring non-Parquet files.

    Args:
        path: Existing dataset directory.

    Returns:
        Existing dataset table, or ``None`` when no Parquet files exist.
    """
    parquet_files: list[Path] = list(path.rglob("*.parquet"))
    if not parquet_files:
        return None
    return ds.dataset(
        str(path),
        format="parquet",
        partitioning="hive",
        exclude_invalid_files=True,
    ).to_table()


def _align_tables(
    existing: pa.Table,
    incoming: pa.Table,
) -> tuple[pa.Table, pa.Table]:
    """Align existing and incoming tables to a common promoted schema.

    Args:
        existing: Rows already stored in the dataset.
        incoming: New rows to append.

    Returns:
        Existing and incoming tables cast to the same unified schema.

    Raises:
        ValueError: If the schemas cannot be unified safely.
    """
    if existing.schema == incoming.schema:
        return existing, incoming
    try:
        aligned_incoming: pa.Table = incoming.select(existing.column_names)
        unified_schema: pa.Schema = pa.unify_schemas(
            [existing.schema, aligned_incoming.schema],
            promote_options="permissive",
        )
        return existing.cast(unified_schema), aligned_incoming.cast(unified_schema)
    except (pa.ArrowInvalid, pa.ArrowTypeError, KeyError) as exc:
        raise ValueError(
            "Incompatible schemas when appending to existing dataset: "
            f"{existing.schema} vs {incoming.schema}"
        ) from exc


def _replace_sources(existing: pa.Table, incoming: pa.Table) -> pa.Table:
    """Combine existing and incoming rows, replacing rows per source URL.

    Compatible schema differences are promoted to a unified schema before
    filtering and concatenation.

    Args:
        existing: Rows already stored in the dataset.
        incoming: New rows to append.

    Returns:
        Combined table where rows from incoming source URLs are replaced.

    Raises:
        ValueError: If the schemas cannot be unified safely.
    """
    if incoming.num_rows == 0:
        return existing
    aligned_existing, aligned_incoming = _align_tables(existing, incoming)
    if (
        "source_url" not in aligned_existing.column_names
        or "source_url" not in aligned_incoming.column_names
    ):
        return pa.concat_tables([aligned_existing, aligned_incoming])
    incoming_sources: set[str] = {
        str(value)
        for value in aligned_incoming.column("source_url").to_pylist()
        if value is not None
    }
    existing_sources: list[str | None] = aligned_existing.column(
        "source_url"
    ).to_pylist()
    keep_mask: pa.Array = pa.array(
        [value not in incoming_sources for value in existing_sources],
        type=pa.bool_(),
    )
    filtered: pa.Table = aligned_existing.filter(keep_mask)
    return pa.concat_tables([filtered, aligned_incoming])


def _write_parquet_atomic(table: pa.Table, path: Path, partition_by: list[str]) -> None:
    """Write a Parquet dataset atomically by replacing the directory.

    Args:
        table: Table to persist.
        path: Destination dataset directory.
        partition_by: Column names used for hive partitioning.
    """
    temp_dir: Path = Path(tempfile.mkdtemp(dir=path.parent, prefix=f".{path.name}."))
    try:
        if partition_by:
            pq.write_to_dataset(
                table,
                root_path=str(temp_dir),
                partition_cols=partition_by,
                compression="snappy",
            )
        else:
            pq.write_table(table, temp_dir / "data.parquet", compression="snappy")
        if path.exists():
            shutil.rmtree(path)
        temp_dir.replace(path)
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def _write_delta(
    dataframe: DataFrame,
    path: Path,
    partition_by: list[str],
    mode: str,
) -> None:
    """Write a dataframe to a Delta Lake table.

    Args:
        dataframe: Polars or pandas dataframe to persist.
        path: Destination Delta table directory.
        partition_by: Column names used for partitioning.
        mode: Delta write mode (``append`` or ``overwrite``).

    Raises:
        ModuleNotFoundError: If the optional ``deltalake`` package is missing.
    """
    try:
        from deltalake import write_deltalake
    except ModuleNotFoundError as exc:  # pragma: no cover - optional dependency
        raise ModuleNotFoundError("deltalake is not installed.") from exc

    table = _to_arrow_table(dataframe)
    write_deltalake(
        str(path),
        table,
        mode=mode,
        partition_by=partition_by or None,
    )


def _write_manifest(request: StorageRequest, sheet: str, path: Path) -> None:
    """Write a JSON manifest describing a stored sheet.

    Args:
        request: Storage request with dataset metadata.
        sheet: Sheet name being stored.
        path: Manifest file path outside the Parquet dataset directory.
    """
    schema = request.dataset.schema_.get(sheet, {})
    manifest = {
        "sheet": sheet,
        "format": request.format,
        "mode": request.mode,
        "partition_by": request.partition_by or [],
        "schema_fingerprint": _schema_snapshot_name(request.dataset, sheet),
        "columns": schema,
        "column_mapping": request.dataset.column_mapping.get(sheet, {}),
        "row_count": request.dataset.row_counts.get(sheet, 0),
        "dropped_rows": request.dataset.dropped_rows.get(sheet, 0),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2, default=str),
        encoding="utf-8",
    )


def _schema_snapshot_name(dataset: NormalizedDataset, sheet: str) -> str:
    """Return the schema version directory name for a sheet.

    Args:
        dataset: Normalized dataset containing schema reports.
        sheet: Sheet name to inspect.

    Returns:
        Directory name in the form ``schema=<fingerprint>``.
    """
    report = dataset.schema_report.get(sheet, {})
    fingerprint = report.get("schema_fingerprint")
    if isinstance(fingerprint, str) and fingerprint:
        return f"schema={fingerprint}"
    schema = dataset.schema_.get(sheet, {})
    payload = json.dumps(list(schema.items()), ensure_ascii=True, separators=(",", ":"))
    fingerprint = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]
    return f"schema={fingerprint}"


def _to_arrow_table(dataframe: DataFrame) -> pa.Table:
    """Convert a supported dataframe to a PyArrow table.

    Args:
        dataframe: Polars or pandas dataframe to convert.

    Returns:
        Arrow table representation of the dataframe.

    Raises:
        ValueError: If the dataframe type is unsupported.
    """
    if isinstance(dataframe, pl.DataFrame):
        return dataframe.to_arrow()
    if isinstance(dataframe, pd.DataFrame):
        return pa.Table.from_pandas(dataframe, preserve_index=False)
    raise ValueError("Unsupported dataframe type for storage.")


def _safe_name(value: str) -> str:
    """Replace characters unsafe for directory names with underscores.

    Args:
        value: Raw sheet name.

    Returns:
        Filesystem-safe name.
    """
    return "".join(
        char if char.isalnum() or char in {"_", "-"} else "_" for char in value
    )
