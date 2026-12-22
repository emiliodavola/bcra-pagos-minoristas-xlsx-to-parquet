"""Pydantic models and result types for the BCRA payments pipeline."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import pandas as pd
import polars as pl
from pydantic import BaseModel, ConfigDict, Field

type DataFrame = pd.DataFrame | pl.DataFrame


class DiscoveryRequest(BaseModel):
    """Request parameters for discovering candidate XLSX files."""

    source_url: str
    match_rules: list[str]
    api_url: str = "https://svc-index.bcra.gob.ar"
    timeout_seconds: int = Field(default=30, gt=0)


class DiscoveredFile(BaseModel):
    """A candidate file found during discovery."""

    url: str
    filename: str
    modified_at: datetime | None = None
    version: str | None = None


class DiscoveryResult(BaseModel):
    """Result of a discovery run, including all candidates and the selected file."""

    source_url: str
    selected: DiscoveredFile
    candidates: list[DiscoveredFile]
    discovered_at: datetime
    selection_reason: str


class DownloadRequest(BaseModel):
    """Parameters for downloading a single file."""

    url: str
    output_dir: Path
    filename: str | None = None
    expected_sha256: str | None = None
    allow_overwrite: bool = False


class DownloadResult(BaseModel):
    """Metadata describing a downloaded file."""

    url: str
    path: Path
    size_bytes: int
    sha256: str
    etag: str | None
    last_modified: datetime | None
    downloaded_at: datetime


class SourceProvenance(BaseModel):
    """Provenance metadata for a workbook processed from a local path."""

    source_url: str
    source_sha256: str | None = None
    source_version: str | None = None


class ParsingMetadata(BaseModel):
    """Structural metadata extracted from a parsed workbook."""

    sheet_names: list[str]
    row_counts: dict[str, int]
    column_counts: dict[str, int]
    inferred_types: dict[str, dict[str, str]]
    header_row_index: dict[str, int]


class ParsedDataset(BaseModel):
    """Parsed workbook sheets together with their structural metadata."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    sheets: dict[str, DataFrame]
    metadata: ParsingMetadata


class NormalizedDataset(BaseModel):
    """Normalized sheets with schema, column mapping and row-count metadata."""

    model_config = ConfigDict(arbitrary_types_allowed=True, populate_by_name=True)

    sheets: dict[str, DataFrame]
    schema_: dict[str, dict[str, str]] = Field(alias="schema")
    column_mapping: dict[str, dict[str, str]]
    row_counts: dict[str, int]
    dropped_rows: dict[str, int]
    schema_report: dict[str, dict[str, Any]] = Field(default_factory=dict)


class StorageRequest(BaseModel):
    """Parameters for writing a normalized dataset to a storage backend."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    dataset: NormalizedDataset
    output_path: Path
    format: Literal["parquet", "delta"]
    partition_by: list[str] | None = None
    mode: Literal["append", "overwrite"] = "append"


class StorageResult(BaseModel):
    """Result metadata for stored dataset sheets."""

    paths: dict[str, Path]
    format: str
    row_counts: dict[str, int]
    version: int | None = None
