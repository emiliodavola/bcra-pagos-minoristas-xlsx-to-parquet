"""Tests for CLI metadata serialization."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
from typer.testing import CliRunner

from bcra_pagos_minoristas.cli import app
from bcra_pagos_minoristas.models import (
    DiscoveredFile,
    DiscoveryResult,
    DownloadResult,
    NormalizedDataset,
    StorageResult,
)

_EXPECTED_METADATA_KEYS: set[str] = {
    "schema",
    "column_mapping",
    "row_counts",
    "dropped_rows",
    "schema_report",
}


def _write_sample_xlsx(path: Path) -> None:
    """Create a minimal XLSX file for CLI metadata tests.

    Args:
        path: Destination workbook path.
    """
    pd.DataFrame(
        {
            "Concepto": ["Cheques", "Transferencias"],
            "Cantidad": [100, 200],
        }
    ).to_excel(path, header=False, index=False)


def test_cli_build_metadata_excludes_sheets(tmp_path: Path, monkeypatch) -> None:
    """Serialize build metadata without embedding dataframe contents."""
    raw_dir = tmp_path / "raw"
    storage_dir = tmp_path / "curated"
    raw_dir.mkdir()
    storage_dir.mkdir()
    _write_sample_xlsx(raw_dir / "sample.xlsx")
    config_path = tmp_path / "bcra.toml"
    config_path.write_text(
        "\n".join(
            [
                "[source]",
                'mode = "latest"',
                "[download]",
                f'output_dir = "{raw_dir.as_posix()}"',
                "[storage]",
                f'output_dir = "{storage_dir.as_posix()}"',
                'format = "parquet"',
                'mode = "overwrite"',
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, ["build", "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    payload = json.loads(
        (tmp_path / "data" / "metadata" / "build.json").read_text(encoding="utf-8")
    )
    if "results" in payload:
        normalized = payload["results"][0]["normalized"]
    else:
        normalized = payload["normalized"]
    assert set(normalized) == _EXPECTED_METADATA_KEYS
    assert isinstance(normalized["row_counts"], dict)
    assert isinstance(normalized["schema"], dict)


def test_cli_run_metadata_excludes_sheets(tmp_path: Path, monkeypatch) -> None:
    """Serialize run metadata without embedding dataframe contents."""
    normalized = NormalizedDataset(
        sheets={"Sheet1": pd.DataFrame({"a": [1, 2]})},
        schema_={"Sheet1": {"a": "int64"}},  # type: ignore[call-arg]
        column_mapping={"Sheet1": {"a": "a"}},
        row_counts={"Sheet1": 2},
        dropped_rows={"Sheet1": 0},
        schema_report={"Sheet1": {"schema_fingerprint": "abc"}},
    )
    storage = StorageResult(
        paths={"Sheet1": tmp_path / "curated" / "Sheet1" / "schema=abc"},
        format="parquet",
        row_counts={"Sheet1": 2},
    )
    selected = DiscoveredFile(
        url="https://example.com/file.xlsx",
        filename="file.xlsx",
        version="2024.05",
    )
    discovery = DiscoveryResult(
        source_url="https://example.com",
        selected=selected,
        candidates=[selected],
        discovered_at=datetime(2024, 5, 25, tzinfo=UTC),
        selection_reason="version",
    )
    download = DownloadResult(
        url=selected.url,
        path=tmp_path / "file.xlsx",
        size_bytes=10,
        sha256="abc",
        etag=None,
        last_modified=None,
        downloaded_at=datetime(2024, 5, 25, tzinfo=UTC),
    )
    monkeypatch.setattr(
        "bcra_pagos_minoristas.cli.run_all",
        lambda settings: {
            "discovery": discovery,
            "downloads": [download],
            "results": [
                {
                    "download": download,
                    "normalized": normalized,
                    "storage": storage,
                }
            ],
        },
    )
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, ["run"])

    assert result.exit_code == 0, result.output
    payload = json.loads(
        (tmp_path / "data" / "metadata" / "run.json").read_text(encoding="utf-8")
    )
    metadata = payload["results"][0]["normalized"]
    assert set(metadata) == _EXPECTED_METADATA_KEYS
    assert metadata["row_counts"] == {"Sheet1": 2}
    assert metadata["schema"] == {"Sheet1": {"a": "int64"}}


def test_cli_fetch_writes_metadata_on_success(tmp_path: Path, monkeypatch) -> None:
    """Write fetch metadata and exit successfully when downloads succeed."""
    selected = DiscoveredFile(
        url="https://example.com/file.xlsx",
        filename="file.xlsx",
        version="2024.05",
    )
    discovery = DiscoveryResult(
        source_url="https://example.com",
        selected=selected,
        candidates=[selected],
        discovered_at=datetime(2024, 5, 25, tzinfo=UTC),
        selection_reason="version",
    )
    download = DownloadResult(
        url=selected.url,
        path=tmp_path / "raw" / "file.xlsx",
        size_bytes=10,
        sha256="abc",
        etag=None,
        last_modified=None,
        downloaded_at=datetime(2024, 5, 25, tzinfo=UTC),
    )
    monkeypatch.setattr(
        "bcra_pagos_minoristas.cli.run_fetch",
        lambda settings: {
            "discovery": discovery,
            "downloads": [download],
            "failures": [],
            "requested": 1,
        },
    )
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, ["fetch"])

    assert result.exit_code == 0, result.output
    payload = json.loads(
        (tmp_path / "data" / "metadata" / "fetch.json").read_text(encoding="utf-8")
    )
    assert payload["discovery"]["selected"]["filename"] == "file.xlsx"
    assert payload["downloads"][0]["sha256"] == "abc"
    assert payload["failures"] == []


def test_cli_parse_writes_metadata(tmp_path: Path, monkeypatch) -> None:
    """Write parse metadata for the downloaded workbook."""
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    _write_sample_xlsx(raw_dir / "sample.xlsx")
    config_path = tmp_path / "bcra.toml"
    config_path.write_text(
        f'[download]\noutput_dir = "{raw_dir.as_posix()}"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, ["parse", "--config", str(config_path)])

    assert result.exit_code == 0, result.output
    payload = json.loads(
        (tmp_path / "data" / "metadata" / "parse.json").read_text(encoding="utf-8")
    )
    metadata = payload["metadata"]
    assert "sheets" not in metadata
    assert metadata["sheet_names"] == ["Sheet1"]
    assert "Sheet1" in metadata["row_counts"]
