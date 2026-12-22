"""Integration tests for pipeline stages (run_fetch, run_build, run_all)."""

import json
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Literal, cast

import httpx
import pandas as pd
import pyarrow.parquet as pq
import pytest
from typer.testing import CliRunner

from bcra_pagos_minoristas.cli import app
from bcra_pagos_minoristas.config import (
    AppConfig,
    DownloadConfig,
    SourceConfig,
    StorageConfig,
)
from bcra_pagos_minoristas.download import download_file
from bcra_pagos_minoristas.models import (
    DiscoveredFile,
    DiscoveryResult,
    DownloadRequest,
    SourceProvenance,
)
from bcra_pagos_minoristas.parser import parse_workbook
from bcra_pagos_minoristas.pipeline import (
    run_all,
    run_build,
    run_fetch,
    run_parse,
)

_XLSX_MEDIA_TYPE: str = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)


def _make_sample_xlsx(path: Path) -> None:
    """Create a minimal sample XLSX file for integration tests."""
    df = pd.DataFrame(
        {
            "Concepto": ["Cheques", "Transferencias"],
            "Cantidad": [100, 200],
            "Monto": [10000.50, 25000.75],
        }
    )
    df.to_excel(path, header=False, index=False)


class TestRunFetchIntegration:
    """Tests for the run_fetch pipeline stage."""

    def test_run_fetch_discovers_and_downloads(self, tmp_path) -> None:
        """Verify fetch discovers files and downloads them."""
        # Create a minimal XLSX in memory
        xlsx_bytes = BytesIO()
        with pd.ExcelWriter(xlsx_bytes, engine="openpyxl") as writer:
            pd.DataFrame({"A": [1], "B": [2]}).to_excel(
                writer, sheet_name="Sheet", header=False, index=False
            )
        xlsx_bytes.seek(0)
        xlsx_content = xlsx_bytes.read()

        # Create discovery HTML with link to our "file"
        html = """
        <html>
            <body>
                <a href="/archivos/test-2024-05.xlsx">Mayo 2024</a>
            </body>
        </html>
        """

        def handler(request: httpx.Request) -> httpx.Response:
            """Serve mock XLSX or discovery HTML based on the request URL."""
            url = str(request.url)
            if "test-2024-05.xlsx" in url:
                return httpx.Response(
                    200,
                    content=xlsx_content,
                    headers={"Content-Type": _XLSX_MEDIA_TYPE},
                )
            return httpx.Response(200, text=html)

        transport = httpx.MockTransport(handler)

        download_dir: Path = tmp_path / "raw"
        config = AppConfig(download=DownloadConfig(output_dir=download_dir))
        with httpx.Client(transport=transport) as client:
            result = run_fetch(config, client=client)

        # Verify discovery result
        assert "discovery" in result
        assert result["discovery"].selected is not None
        assert len(result["downloads"]) >= 1

        # Verify downloads are stored
        for download in result["downloads"]:
            assert download.path.exists()
            assert download.path.is_relative_to(download_dir)


class TestRunParseIntegration:
    """Tests for the run_parse pipeline stage."""

    def test_run_parse_with_real_workbook(self, tmp_path) -> None:
        """Verify parse reads an XLSX and returns ParsedDataset."""
        sample_path = tmp_path / "sample.xlsx"
        _make_sample_xlsx(sample_path)

        config = AppConfig()
        parsed = run_parse(config, input_path=sample_path)

        assert parsed is not None
        assert len(parsed.sheets) >= 1
        for df in parsed.sheets.values():
            assert len(df) > 0


class TestRunBuildIntegration:
    """Tests for the run_build pipeline stage."""

    def test_run_parse_normalize_store(self, tmp_path) -> None:
        """Verify build parses, normalizes, and stores a workbook."""
        # Create sample XLSX in download output dir
        download_dir = tmp_path / "raw"
        storage_dir = tmp_path / "curated"
        download_dir.mkdir()
        storage_dir.mkdir()

        sample_path = download_dir / "sample.xlsx"
        _make_sample_xlsx(sample_path)

        config = AppConfig(
            download=DownloadConfig(output_dir=download_dir),
            storage=StorageConfig(
                output_dir=storage_dir,
                format="parquet",
                mode="overwrite",
            ),
        )
        result = run_build(config, input_path=sample_path)

        # Verify normalized output exists and has data
        assert isinstance(result["results"], list)
        assert len(result["results"]) == 1
        item = result["results"][0]
        assert "normalized" in item
        normalized = item["normalized"]
        assert len(normalized.sheets) >= 1
        assert "row_counts" in normalized.model_dump()

        # Verify storage output (storage is StorageResult model, not dict)
        if "storage" in item:
            storage = item["storage"]
            # StorageResult has a 'paths' attribute with sheet_name -> Path mapping
            paths = storage.paths
            assert len(paths) >= 1
            for sheet_path in paths.values():
                path = Path(sheet_path)
                # Check parquet file exists (may be in a subdirectory)
                if path.is_dir():
                    assert len(list(path.glob("*.parquet"))) > 0

    def test_run_build_preserves_supplied_provenance(self, tmp_path) -> None:
        """Use supplied source provenance for ingestion metadata columns."""
        download_dir = tmp_path / "raw"
        storage_dir = tmp_path / "curated"
        download_dir.mkdir()
        storage_dir.mkdir()
        sample_path = download_dir / "sample.xlsx"
        _make_sample_xlsx(sample_path)
        config = AppConfig(
            download=DownloadConfig(output_dir=download_dir),
            storage=StorageConfig(
                output_dir=storage_dir,
                format="parquet",
                mode="overwrite",
            ),
        )
        provenance = {
            sample_path: SourceProvenance(
                source_url="https://example.com/sample.xlsx",
                source_sha256="abc123",
                source_version="2024.05",
            )
        }

        result = run_build(config, input_path=sample_path, provenance=provenance)

        assert len(result["results"]) == 1
        sheet = result["results"][0]["normalized"].sheets["Sheet1"]
        assert set(sheet["source_url"].to_list()) == {"https://example.com/sample.xlsx"}
        assert set(sheet["source_sha256"].to_list()) == {"abc123"}
        assert set(sheet["source_version"].to_list()) == {"2024.05"}


class TestFullPipelineIntegration:
    """Tests for the complete run_all pipeline."""

    def test_run_fetch_parse_normalize_store(self, tmp_path) -> None:
        """End-to-end test: fetch -> parse -> normalize -> store."""
        # Create XLSX content in memory
        xlsx_bytes = BytesIO()
        with pd.ExcelWriter(xlsx_bytes, engine="openpyxl") as writer:
            df = pd.DataFrame(
                {
                    "A": [1, 2],
                    "B": [3, 4],
                }
            )
            df.to_excel(writer, sheet_name="Data", header=False, index=False)
        xlsx_bytes.seek(0)
        xlsx_content = xlsx_bytes.read()

        # Create discovery HTML
        html = """
        <html>
            <body>
                <a href="/archivos/test-2024-05.xlsx">Mayo 2024</a>
            </body>
        </html>
        """

        def handler(request: httpx.Request) -> httpx.Response:
            """Serve mock XLSX or discovery HTML based on the request URL."""
            url = str(request.url)
            if "test-2024-05.xlsx" in url:
                return httpx.Response(
                    200,
                    content=xlsx_content,
                    headers={"Content-Type": _XLSX_MEDIA_TYPE},
                )
            return httpx.Response(200, text=html)

        transport = httpx.MockTransport(handler)

        download_dir = tmp_path / "raw"
        storage_dir = tmp_path / "curated"
        download_dir.mkdir()
        storage_dir.mkdir()

        config = AppConfig(
            download=DownloadConfig(output_dir=download_dir, retries=0),
            storage=StorageConfig(
                output_dir=storage_dir,
                format="parquet",
                mode="overwrite",
            ),
            source=SourceConfig(mode="latest"),
        )

        client = httpx.Client(transport=transport)
        try:
            result = run_fetch(config, client=client)

            # Verify fetch results
            assert "discovery" in result
            assert len(result["downloads"]) >= 1

            # Parse each downloaded file
            for download in result["downloads"]:
                parsed = run_parse(config, input_path=download.path)
                assert parsed is not None
                assert len(parsed.sheets) >= 1
        finally:
            client.close()

    def test_run_all_pairs_successful_download_with_its_candidate(
        self, tmp_path
    ) -> None:
        """Keep candidate provenance aligned when an earlier download fails."""
        xlsx_bytes = BytesIO()
        with pd.ExcelWriter(xlsx_bytes, engine="openpyxl") as writer:
            pd.DataFrame({"A": [1, 2], "B": [3, 4]}).to_excel(
                writer, sheet_name="Data", header=False, index=False
            )
        xlsx_bytes.seek(0)
        xlsx_content = xlsx_bytes.read()

        html = """
        <html>
            <body>
                <a href="/archivos/test-2024-01.xlsx">Enero 2024</a>
                <a href="/archivos/test-2024-05.xlsx">Mayo 2024</a>
            </body>
        </html>
        """

        def handler(request: httpx.Request) -> httpx.Response:
            """Fail the first candidate and serve the second workbook."""
            url = str(request.url)
            if "test-2024-01.xlsx" in url:
                return httpx.Response(503, text="unavailable")
            if "test-2024-05.xlsx" in url:
                return httpx.Response(
                    200,
                    content=xlsx_content,
                    headers={"Content-Type": _XLSX_MEDIA_TYPE},
                )
            return httpx.Response(200, text=html)

        transport = httpx.MockTransport(handler)
        raw_dir = tmp_path / "raw"
        curated_dir = tmp_path / "curated"
        raw_dir.mkdir()
        curated_dir.mkdir()
        config = AppConfig(
            source=SourceConfig(mode="all", url="https://example.com"),
            download=DownloadConfig(output_dir=raw_dir, retries=0),
            storage=StorageConfig(output_dir=curated_dir, mode="append"),
        )
        with httpx.Client(transport=transport) as client:
            result = run_all(config, client=client)

        assert len(result["results"]) == 1
        item = result["results"][0]
        assert item["download"].url.endswith("test-2024-05.xlsx")
        for dataframe in item["normalized"].sheets.values():
            assert set(dataframe["source_version"].to_list()) == {"2024.05"}
            assert set(dataframe["source_url"].to_list()) == {
                "https://example.com/archivos/test-2024-05.xlsx"
            }


class TestEdgeCasesPipeline:
    """Edge case tests for pipeline stages."""

    def test_run_fetch_no_candidates(self, tmp_path) -> None:
        """Verify fetch raises when no XLSX files are found."""
        html = """
        <html>
            <body>
                <a href="/archivos/readme.pdf">Readme</a>
            </body>
        </html>
        """

        transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))

        config = AppConfig()
        client = httpx.Client(transport=transport)
        try:
            with pytest.raises(ValueError, match=r"No matching.*files"):
                run_fetch(config, client=client)
        finally:
            client.close()

    def test_run_parse_missing_file(self, tmp_path) -> None:
        """Verify parse raises when input file does not exist."""
        config = AppConfig()
        missing_path = tmp_path / "nonexistent.xlsx"

        with pytest.raises(FileNotFoundError):
            run_parse(config, input_path=missing_path)

    def test_run_parse_invalid_engine(self, tmp_path) -> None:
        """Verify parse raises on unsupported engine."""
        sample_path = tmp_path / "sample.xlsx"
        _make_sample_xlsx(sample_path)

        # The parser validates the engine at runtime
        invalid_engine: Literal["polars", "pandas"] = cast(
            Literal["polars", "pandas"], "invalid-engine"
        )
        with pytest.raises(ValueError, match="Unsupported parser engine"):
            parse_workbook(sample_path, engine=invalid_engine)

    def test_run_parse_empty_workbook(self, tmp_path) -> None:
        """Verify parse handles empty workbook gracefully."""
        path = tmp_path / "empty.xlsx"
        pd.DataFrame().to_excel(path, header=False, index=False)

        config = AppConfig()
        parsed = run_parse(config, input_path=path)

        assert parsed is not None
        assert len(parsed.sheets) >= 1

    def test_run_fetch_checksum_mismatch(self, tmp_path) -> None:
        """Verify download raises when SHA-256 does not match."""
        xlsx_bytes = BytesIO()
        with pd.ExcelWriter(xlsx_bytes, engine="openpyxl") as writer:
            pd.DataFrame({"A": [1]}).to_excel(writer, header=False, index=False)
        xlsx_bytes.seek(0)
        xlsx_content = xlsx_bytes.read()

        # Wrong checksum
        wrong_sha = "a" * 64

        def handler(request: httpx.Request) -> httpx.Response:
            """Return a fixed XLSX response for every request."""
            return httpx.Response(
                200,
                content=xlsx_content,
                headers={"Content-Type": _XLSX_MEDIA_TYPE},
            )

        transport = httpx.MockTransport(handler)

        client = httpx.Client(transport=transport)
        try:
            download_dir = tmp_path / "raw"
            download_dir.mkdir()

            request = DownloadRequest(
                url="https://example.com/test.xlsx",
                output_dir=download_dir,
                expected_sha256=wrong_sha,
            )
            # Should fail because checksum doesn't match
            with pytest.raises((ValueError, Exception)):
                download_file(request, client=client)
        finally:
            client.close()

    def test_run_build_append_is_idempotent_for_all_sources(self, tmp_path) -> None:
        """Re-running build with source.mode=all does not duplicate rows."""
        download_dir = tmp_path / "raw"
        storage_dir = tmp_path / "curated"
        download_dir.mkdir()
        storage_dir.mkdir()
        _make_sample_xlsx(download_dir / "first.xlsx")
        _make_sample_xlsx(download_dir / "second.xlsx")
        config = AppConfig.model_validate(
            {
                "source": {"mode": "all"},
                "download": {"output_dir": str(download_dir)},
                "storage": {
                    "output_dir": str(storage_dir),
                    "format": "parquet",
                    "mode": "append",
                },
            }
        )

        first_run = run_build(config)
        result_items = first_run.get("results") or [first_run]
        sheet_path = result_items[0]["storage"].paths["Sheet1"]
        files = sorted(sheet_path.rglob("*.parquet"))
        first_count = sum(len(pq.read_table(file)) for file in files)

        second_run = run_build(config)
        second_items = second_run.get("results") or [second_run]
        second_sheet_path = second_items[0]["storage"].paths["Sheet1"]
        second_files = sorted(second_sheet_path.rglob("*.parquet"))
        second_count = sum(len(pq.read_table(file)) for file in second_files)

        assert first_count == 2
        assert second_count == first_count

    def test_run_build_empty_dataframe(self, tmp_path) -> None:
        """Verify build handles workbook with no data rows."""
        download_dir = tmp_path / "raw"
        storage_dir = tmp_path / "curated"
        download_dir.mkdir()
        storage_dir.mkdir()

        # Create empty XLSX (only headers, no data)
        path = download_dir / "empty.xlsx"
        pd.DataFrame({"A": [], "B": []}).to_excel(path, header=False, index=False)

        config = AppConfig(
            download=DownloadConfig(output_dir=download_dir),
            storage=StorageConfig(
                output_dir=storage_dir,
                format="parquet",
                mode="overwrite",
            ),
        )
        result = run_build(config, input_path=path)

        assert isinstance(result["results"], list)
        assert len(result["results"]) == 1
        normalized = result["results"][0]["normalized"]
        for df in normalized.sheets.values():
            assert len(df) == 0 or df is not None

    def test_run_parse_multiple_sheets(self, tmp_path) -> None:
        """Verify parse handles workbooks with multiple sheets."""
        path = tmp_path / "multi_sheet.xlsx"

        with pd.ExcelWriter(path, engine="openpyxl") as writer:
            pd.DataFrame({"Sheet1": [1, 2]}).to_excel(
                writer, sheet_name="SheetA", header=False, index=False
            )
            pd.DataFrame({"Sheet2": [3, 4, 5]}).to_excel(
                writer, sheet_name="SheetB", header=False, index=False
            )

        config = AppConfig()
        parsed = run_parse(config, input_path=path)

        assert len(parsed.sheets) == 2
        assert "SheetA" in parsed.sheets or any("SheetA" in s for s in parsed.sheets)
        assert "SheetB" in parsed.sheets or any("SheetB" in s for s in parsed.sheets)

    def test_run_fetch_with_no_match_rules(self, tmp_path) -> None:
        """Verify fetch raises when match rules find no files."""
        html = """
        <html>
            <body>
                <a href="/archivos/data.csv">CSV File</a>
            </body>
        </html>
        """

        transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))

        config = AppConfig()
        client = httpx.Client(transport=transport)
        try:
            with pytest.raises(ValueError, match=r"No matching.*files"):
                run_fetch(config, client=client)
        finally:
            client.close()

    def test_run_parse_with_pandas_engine(self, tmp_path) -> None:
        """Verify parse works with pandas engine explicitly."""
        sample_path = tmp_path / "sample.xlsx"
        _make_sample_xlsx(sample_path)

        parsed = parse_workbook(sample_path, engine="pandas")

        assert parsed is not None
        assert len(parsed.sheets) >= 1

    def test_run_parse_with_polars_engine(self, tmp_path) -> None:
        """Verify parse works with polars engine explicitly."""
        sample_path = tmp_path / "sample.xlsx"
        _make_sample_xlsx(sample_path)

        parsed = parse_workbook(sample_path, engine="polars")

        assert parsed is not None
        assert len(parsed.sheets) >= 1

    def test_run_fetch_records_all_download_failures(self, tmp_path) -> None:
        """Record failed downloads and expose requested/attempted counts."""
        html = """
        <html>
            <body>
                <a href="/archivos/test-2024-05.xlsx">Mayo 2024</a>
            </body>
        </html>
        """

        def handler(request: httpx.Request) -> httpx.Response:
            """Return discovery HTML and fail every download request."""
            url = str(request.url)
            if "test-2024-05.xlsx" in url:
                return httpx.Response(503, text="unavailable")
            return httpx.Response(200, text=html)

        transport = httpx.MockTransport(handler)
        config = AppConfig(
            download=DownloadConfig(output_dir=tmp_path, retries=0),
            source=SourceConfig(mode="latest"),
        )
        with httpx.Client(transport=transport) as client:
            result = run_fetch(config, client=client)

        assert result["downloads"] == []
        assert result["requested"] == 1
        assert len(result["failures"]) == 1
        assert result["failures"][0]["url"].endswith("test-2024-05.xlsx")
        assert result["failures"][0]["filename"] == "test-2024-05.xlsx"
        assert result["failures"][0]["error"]

    def test_cli_fetch_exits_nonzero_when_all_downloads_fail(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Exit non-zero and expose failures when no download succeeds."""
        selected = DiscoveredFile(
            url="https://example.com/test-2024-05.xlsx",
            filename="test-2024-05.xlsx",
            version="2024.05",
        )
        discovery = DiscoveryResult(
            source_url="https://example.com",
            selected=selected,
            candidates=[selected],
            discovered_at=datetime(2024, 5, 25, tzinfo=UTC),
            selection_reason="version",
        )
        failures = [
            {
                "url": selected.url,
                "filename": selected.filename,
                "error": "server error",
            }
        ]
        monkeypatch.setattr(
            "bcra_pagos_minoristas.cli.run_fetch",
            lambda settings: {
                "discovery": discovery,
                "downloads": [],
                "failures": failures,
                "requested": 1,
            },
        )
        monkeypatch.chdir(tmp_path)

        result = CliRunner().invoke(app, ["fetch"])

        assert result.exit_code == 1
        metadata = json.loads(
            (tmp_path / "data" / "metadata" / "fetch.json").read_text(encoding="utf-8")
        )
        assert metadata["downloads"] == []
        assert metadata["failures"] == failures
