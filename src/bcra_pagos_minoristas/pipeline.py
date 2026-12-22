"""Pipeline orchestration for the BCRA payments ETL stages."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

import httpx
import pandas as pd
import polars as pl

from .config import AppConfig
from .discovery import discover_files, sort_candidates
from .download import download_file
from .logging_utils import get_logger, log_event
from .models import (
    DiscoveredFile,
    DiscoveryRequest,
    DownloadRequest,
    DownloadResult,
    ParsedDataset,
)
from .normalization import normalize_dataset
from .parser import parse_workbook
from .storage import store_dataset

_LOGGER = get_logger(__name__)

if TYPE_CHECKING:
    from .models import (
        DataFrame,
        NormalizedDataset,
        SourceProvenance,
        StorageRequest,
    )


def run_fetch(config: AppConfig, *, client: httpx.Client | None = None) -> dict:
    """Discover and download files according to the configuration.

    Args:
        config: Application configuration.
        client: Optional HTTP client to reuse.

    Returns:
        A dictionary with the discovery result, successful downloads,
        candidate/download pairs, requested count and failure details.
    """
    discovery_request = DiscoveryRequest(
        source_url=config.source.url,
        match_rules=config.source.match_rules,
        api_url=config.source.api_url,
        timeout_seconds=config.source.timeout_seconds,
    )
    discovery_result = discover_files(discovery_request, client=client)
    candidates = _select_candidates(config, discovery_result)
    downloads: list[DownloadResult] = []
    download_pairs: list[tuple[DiscoveredFile, DownloadResult]] = []
    failures: list[dict[str, str]] = []
    for candidate in candidates:
        download_request = DownloadRequest(
            url=candidate.url,
            output_dir=config.download.output_dir,
        )
        try:
            download_result = download_file(
                download_request,
                client=client,
                retries=config.download.retries,
                timeout_seconds=config.download.timeout_seconds,
            )
            downloads.append(download_result)
            download_pairs.append((candidate, download_result))
        except (httpx.HTTPError, OSError, ValueError, RuntimeError) as exc:
            failure = {
                "url": candidate.url,
                "filename": candidate.filename,
                "error": str(exc),
            }
            failures.append(failure)
            log_event(_LOGGER, "download.failed", **failure)
    return {
        "discovery": discovery_result,
        "downloads": downloads,
        "download_pairs": download_pairs,
        "failures": failures,
        "requested": len(candidates),
    }


def run_parse(config: AppConfig, *, input_path: Path | None = None) -> ParsedDataset:
    """Parse a downloaded workbook into a structured dataset.

    Args:
        config: Application configuration.
        input_path: Optional explicit workbook path.

    Returns:
        The parsed dataset.
    """
    path = input_path or _latest_xlsx(config.download.output_dir)
    parsed = parse_workbook(
        path, engine=cast(Literal["polars", "pandas"], config.parser.engine)
    )
    log_event(_LOGGER, "pipeline.parse.completed", input_path=str(path))
    return parsed


def run_build(
    config: AppConfig,
    *,
    input_path: Path | None = None,
    provenance: Mapping[Path, SourceProvenance | dict[str, Any]] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Parse, normalize and store downloaded workbooks.

    Args:
        config: Application configuration.
        input_path: Optional explicit workbook path.
        provenance: Optional mapping from local workbook paths to source
            provenance metadata.

    Returns:
        A dictionary with a ``results`` list containing normalization and
        storage results for the processed files.
    """
    paths = [input_path] if input_path else _local_inputs(config)
    results: list[dict[str, Any]] = []
    for path in paths:
        parsed = run_parse(config, input_path=path)
        normalized = normalize_dataset(parsed, aliases=config.normalization.aliases)
        source = _resolve_provenance(path, provenance)
        normalized = _add_ingestion_metadata(
            normalized,
            ingested_at=datetime.now(UTC),
            source_url=source.source_url,
            source_sha256=source.source_sha256,
            source_version=source.source_version,
        )
        storage_result = store_dataset(request=_storage_request(config, normalized))
        results.append({"normalized": normalized, "storage": storage_result})
    return {"results": results}


def _resolve_provenance(
    path: Path,
    provenance: Mapping[Path, SourceProvenance | dict[str, Any]] | None,
) -> SourceProvenance:
    """Return provenance metadata for a local workbook path.

    Args:
        path: Local workbook path.
        provenance: Optional mapping from local workbook paths to source
            provenance metadata.

    Returns:
        Supplied provenance metadata or a default based on the local path.
    """
    from .models import SourceProvenance

    if provenance is not None:
        entry = provenance.get(path)
        if entry is None:
            entry = provenance.get(path.resolve())
        if entry is not None:
            if isinstance(entry, SourceProvenance):
                return entry
            return SourceProvenance.model_validate(entry)
    return SourceProvenance(source_url=str(path))


def run_all(config: AppConfig, *, client: httpx.Client | None = None) -> dict:
    """Run discovery, download, parsing, normalization and storage end to end.

    Args:
        config: Application configuration.
        client: Optional HTTP client to reuse.

    Returns:
        A dictionary with discovery, downloads and per-file results.

    Raises:
        ValueError: If no files were downloaded successfully.
    """
    fetch_result = run_fetch(config, client=client)
    discovery = fetch_result["discovery"]
    downloads = fetch_result["downloads"]
    download_pairs = fetch_result["download_pairs"]
    if len(download_pairs) == 0:
        raise ValueError("No files downloaded successfully.")

    results: list[dict] = []
    for candidate, download_result in download_pairs:
        parsed = run_parse(config, input_path=download_result.path)
        normalized = normalize_dataset(parsed, aliases=config.normalization.aliases)
        normalized = _add_ingestion_metadata(
            normalized,
            ingested_at=datetime.now(UTC),
            source_url=download_result.url,
            source_sha256=download_result.sha256,
            source_version=candidate.version,
        )
        storage_result = store_dataset(request=_storage_request(config, normalized))
        results.append(
            {
                "download": download_result,
                "normalized": normalized,
                "storage": storage_result,
            }
        )
    return {
        "discovery": discovery,
        "downloads": downloads,
        "failures": fetch_result.get("failures", []),
        "results": results,
    }


def _storage_request(
    config: AppConfig, normalized: NormalizedDataset
) -> StorageRequest:
    """Build a storage request from configuration and normalized data.

    Args:
        config: Application configuration.
        normalized: Normalized dataset to persist.

    Returns:
        Storage request configured for the normalized dataset.
    """
    from .models import StorageRequest

    # `StorageRequest` is imported here at runtime to avoid import cycles.
    # Importing it for type checking allows linters (ruff/mypy) to resolve the name.

    return StorageRequest(
        dataset=normalized,
        output_path=config.storage.output_dir,
        format=cast(Literal["parquet", "delta"], config.storage.format),
        partition_by=config.storage.partition_by,
        mode=cast(Literal["append", "overwrite"], config.storage.mode),
    )


def _latest_xlsx(directory: Path) -> Path:
    """Return the most recently modified XLSX file in a directory.

    Args:
        directory: Directory to scan.

    Returns:
        Path to the newest XLSX file.

    Raises:
        FileNotFoundError: If the directory contains no XLSX files.
    """
    candidates = list(directory.glob("*.xlsx"))
    if not candidates:
        raise FileNotFoundError(f"No XLSX files found in {directory}.")
    return max(candidates, key=lambda path: path.stat().st_mtime)


def _local_inputs(config: AppConfig) -> list[Path]:
    """Return local XLSX inputs according to the configured source mode.

    Args:
        config: Application configuration.

    Returns:
        List of workbook paths to process.

    Raises:
        FileNotFoundError: If no XLSX files are available locally.
    """
    if config.source.mode == "all":
        paths = sorted(config.download.output_dir.glob("*.xlsx"))
        if not paths:
            raise FileNotFoundError(
                f"No XLSX files found in {config.download.output_dir}."
            )
        return paths
    return [_latest_xlsx(config.download.output_dir)]


def _select_candidates(config: AppConfig, discovery_result) -> list:
    """Select discovery candidates for download.

    Args:
        config: Application configuration.
        discovery_result: Result from the discovery stage.

    Returns:
        Candidates in processing order.

    Raises:
        ValueError: If overwrite storage is combined with ``source.mode="all"``.
    """
    if config.source.mode == "all":
        if config.storage.mode == "overwrite":
            raise ValueError(
                "storage.mode='overwrite' is not compatible with source.mode='all'."
            )
        return sort_candidates(discovery_result.candidates, descending=False)
    return [discovery_result.selected]


def _add_ingestion_metadata(
    dataset: NormalizedDataset,
    *,
    ingested_at: datetime,
    source_url: str,
    source_sha256: str | None,
    source_version: str | None,
) -> NormalizedDataset:
    """Append ingestion metadata columns to every sheet in a dataset.

    Args:
        dataset: Normalized dataset to enrich.
        ingested_at: Timestamp of the ingestion run.
        source_url: Source URL or local path.
        source_sha256: Source checksum when available.
        source_version: Source version label when available.

    Returns:
        Dataset copy with ingestion columns and updated schema and mapping.

    Raises:
        TypeError: If a sheet has an unsupported dataframe type.
        ValueError: If an ingestion column already exists in a sheet.
    """
    ingested_at_value = ingested_at.isoformat()
    new_sheets: dict[str, DataFrame] = {}
    new_schema: dict[str, dict[str, str]] = {}
    new_mapping: dict[str, dict[str, str]] = {}
    for sheet, dataframe in dataset.sheets.items():
        _ensure_ingestion_columns_absent(dataframe)
        df: DataFrame = dataframe
        if isinstance(dataframe, pl.DataFrame):
            df = dataframe.with_columns(
                pl.lit(ingested_at_value).alias("ingested_at"),
                pl.lit(source_url).alias("source_url"),
                pl.lit(source_sha256).alias("source_sha256"),
                pl.lit(source_version).alias("source_version"),
            )
            new_schema[sheet] = {k: str(v) for k, v in df.schema.items()}
        elif isinstance(dataframe, pd.DataFrame):
            df = dataframe.copy()
            df["ingested_at"] = ingested_at_value
            df["source_url"] = source_url
            df["source_sha256"] = source_sha256
            df["source_version"] = source_version
            new_schema[sheet] = {k: str(v) for k, v in df.dtypes.items()}
        else:
            raise TypeError("Unsupported dataframe type for ingestion metadata.")

        mapping = dict(dataset.column_mapping.get(sheet, {}))
        for name in ["ingested_at", "source_url", "source_sha256", "source_version"]:
            mapping.setdefault(name, name)
        new_mapping[sheet] = mapping
        new_sheets[sheet] = df

    return dataset.model_copy(
        update={
            "sheets": new_sheets,
            "schema_": new_schema,
            "column_mapping": new_mapping,
        }
    )


def _ensure_ingestion_columns_absent(dataframe: DataFrame) -> None:
    """Raise if a sheet already contains an ingestion metadata column.

    Args:
        dataframe: Dataframe to validate.

    Raises:
        ValueError: If a reserved ingestion column is present.
    """
    existing = set(dataframe.columns)
    for name in ["ingested_at", "source_url", "source_sha256", "source_version"]:
        if name in existing:
            raise ValueError(f"Ingestion column already exists: {name}.")
