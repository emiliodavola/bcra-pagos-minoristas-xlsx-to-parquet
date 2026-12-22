"""Command-line interface for the BCRA payments ETL pipeline."""

from __future__ import annotations

import json
import logging
import time
import warnings
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from .config import load_config
from .logging_utils import configure_logging, get_logger, log_event
from .pipeline import run_all, run_build, run_fetch, run_parse

app = typer.Typer(add_completion=False)
_LOGGER: logging.Logger = get_logger(__name__)


def _configure_cli_logging(level: str, *, verbose: bool) -> int:
    """Configure CLI logging and silence noisy third-party output by default.

    Args:
        level: Requested log level name.
        verbose: Whether structured diagnostic logs are enabled.

    Returns:
        Numeric logging level validated for the requested name.

    Raises:
        ValueError: If the supplied level name is not recognized.
    """
    numeric: int = configure_logging(level)
    package_logger: logging.Logger = logging.getLogger("bcra_pagos_minoristas")
    if not verbose:
        package_logger.setLevel(max(numeric, logging.WARNING))
    third_party_level: int = (
        logging.DEBUG if verbose and numeric <= logging.DEBUG else logging.WARNING
    )
    logging.getLogger("httpx").setLevel(third_party_level)
    logging.getLogger("httpcore").setLevel(third_party_level)
    if not verbose or numeric > logging.DEBUG:
        warnings.filterwarnings(
            "ignore",
            message="Print area cannot be set to Defined name:",
            category=UserWarning,
        )
    return numeric


def _format_bytes(size_bytes: int) -> str:
    """Format a byte count in human-readable units.

    Args:
        size_bytes: Number of bytes to format.

    Returns:
        Human-readable size string.
    """
    value: float = float(size_bytes)
    units: tuple[str, ...] = ("B", "KB", "MB", "GB")
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{int(value)} B"


def _format_duration(seconds: float) -> str:
    """Format elapsed seconds for the run summary.

    Args:
        seconds: Elapsed wall-clock time in seconds.

    Returns:
        Human-readable duration string.
    """
    if seconds < 60.0:
        return f"{seconds:.2f}s"
    minutes: int = int(seconds // 60)
    remaining: float = seconds - minutes * 60
    return f"{minutes}m {remaining:.1f}s"


def _render_run_report(
    result: dict[str, Any],
    *,
    elapsed_seconds: float,
    download_dir: Path,
    storage_dir: Path,
    metadata_path: Path,
) -> None:
    """Render a visual summary of a completed pipeline run.

    Args:
        result: Dictionary returned by ``run_all``.
        elapsed_seconds: Wall-clock run duration in seconds.
        download_dir: Configured raw download directory.
        storage_dir: Configured curated storage directory.
        metadata_path: Path to the written run metadata JSON.
    """
    console: Console = Console()
    discovery: Any = result.get("discovery")
    candidate_count: int = len(discovery.candidates) if discovery is not None else 0
    downloads: list[Any] = list(result.get("downloads", []))
    failures: list[dict[str, Any]] = list(result.get("failures", []))
    results: list[dict[str, Any]] = list(result.get("results", []))
    total_bytes: int = sum(int(download.size_bytes) for download in downloads)
    sheet_count: int = sum(len(item["normalized"].sheets) for item in results)
    row_count: int = sum(sum(item["storage"].row_counts.values()) for item in results)

    summary = Table(
        title="BCRA Pagos Minoristas - Run summary",
        title_style="bold cyan",
        show_header=False,
        expand=False,
    )
    summary.add_column("Metric", style="bold")
    summary.add_column("Value")
    summary.add_row("Candidates discovered", str(candidate_count))
    summary.add_row(
        "Downloads",
        f"{len(downloads)} succeeded, {len(failures)} failed "
        f"({_format_bytes(total_bytes)})",
    )
    summary.add_row("Files processed", str(len(results)))
    summary.add_row("Sheets stored", str(sheet_count))
    summary.add_row("Rows stored", str(row_count))
    summary.add_row("Duration", _format_duration(elapsed_seconds))
    summary.add_row("Raw output", escape(str(download_dir)))
    summary.add_row("Curated output", escape(str(storage_dir)))
    summary.add_row("Metadata", escape(str(metadata_path)))
    console.print(summary)

    if failures:
        failures_table = Table(
            title="Download failures",
            title_style="bold red",
            show_lines=False,
        )
        failures_table.add_column("URL", overflow="fold")
        failures_table.add_column("Error", overflow="fold")
        for failure in failures:
            failures_table.add_row(
                escape(str(failure.get("url", ""))),
                escape(str(failure.get("error", ""))),
            )
        console.print(failures_table)


def _write_metadata(payload: dict, output: Path) -> None:
    """Write a metadata payload as formatted JSON.

    Args:
        payload: Metadata dictionary to serialize.
        output: Destination JSON file path.
    """
    output.parent.mkdir(parents=True, exist_ok=True)
    sanitized: Any = _drop_sheets(payload)
    output.write_text(json.dumps(sanitized, default=str, indent=2), encoding="utf-8")


def _drop_sheets(value: Any) -> Any:
    """Recursively remove ``sheets`` entries from metadata payloads.

    Args:
        value: Payload value to sanitize.

    Returns:
        Sanitized copy without ``sheets`` keys.
    """
    if isinstance(value, dict):
        return {
            key: _drop_sheets(item) for key, item in value.items() if key != "sheets"
        }
    if isinstance(value, list):
        return [_drop_sheets(item) for item in value]
    return value


_VERBOSE_OPTION_HELP: str = "Show structured JSON diagnostic logs"


@app.command()
def fetch(
    config: Path | None = typer.Option(None, "--config", help="Path to bcra.toml"),
    log_level: str = typer.Option("INFO", "--log-level", help="Log verbosity"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help=_VERBOSE_OPTION_HELP),
) -> None:
    """Discover and download matching XLSX files.

    Args:
        config: Path to the TOML configuration file.
        log_level: Logging verbosity level.
        verbose: Whether structured JSON diagnostic logs are enabled.
    """
    _configure_cli_logging(log_level, verbose=verbose)
    settings = load_config(config)
    result = run_fetch(settings)
    _write_metadata(
        {
            "discovery": result["discovery"].model_dump(),
            "downloads": [download.model_dump() for download in result["downloads"]],
            "failures": result.get("failures", []),
        },
        Path("data/metadata/fetch.json"),
    )
    if not result["downloads"]:
        log_event(
            _LOGGER,
            "cli.fetch.failed",
            requested=result.get("requested", 0),
            failure_count=len(result.get("failures", [])),
        )
        raise typer.Exit(code=1)
    log_event(_LOGGER, "cli.fetch.completed")


@app.command()
def parse(
    config: Path | None = typer.Option(None, "--config", help="Path to bcra.toml"),
    log_level: str = typer.Option("INFO", "--log-level", help="Log verbosity"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help=_VERBOSE_OPTION_HELP),
) -> None:
    """Parse downloaded workbooks into structured datasets.

    Args:
        config: Path to the TOML configuration file.
        log_level: Logging verbosity level.
        verbose: Whether structured JSON diagnostic logs are enabled.
    """
    _configure_cli_logging(log_level, verbose=verbose)
    settings = load_config(config)
    parsed = run_parse(settings)
    _write_metadata(
        {"metadata": parsed.metadata.model_dump()},
        Path("data/metadata/parse.json"),
    )
    log_event(_LOGGER, "cli.parse.completed")


@app.command()
def build(
    config: Path | None = typer.Option(None, "--config", help="Path to bcra.toml"),
    log_level: str = typer.Option("INFO", "--log-level", help="Log verbosity"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help=_VERBOSE_OPTION_HELP),
) -> None:
    """Normalize downloaded workbooks and persist them.

    Args:
        config: Path to the TOML configuration file.
        log_level: Logging verbosity level.
        verbose: Whether structured JSON diagnostic logs are enabled.
    """
    _configure_cli_logging(log_level, verbose=verbose)
    settings = load_config(config)
    result = run_build(settings)
    payload = {
        "results": [
            {
                "normalized": item["normalized"].model_dump(by_alias=True),
                "storage": item["storage"].model_dump(),
            }
            for item in result["results"]
        ]
    }
    _write_metadata(payload, Path("data/metadata/build.json"))
    log_event(_LOGGER, "cli.build.completed")


@app.command()
def run(
    config: Path | None = typer.Option(None, "--config", help="Path to bcra.toml"),
    log_level: str = typer.Option("INFO", "--log-level", help="Log verbosity"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help=_VERBOSE_OPTION_HELP),
) -> None:
    """Run the full fetch, parse, normalize and store pipeline.

    Args:
        config: Path to the TOML configuration file.
        log_level: Logging verbosity level.
        verbose: Whether structured JSON diagnostic logs are enabled.
    """
    _configure_cli_logging(log_level, verbose=verbose)
    settings = load_config(config)
    started_at: float = time.perf_counter()
    result = run_all(settings)
    elapsed_seconds: float = time.perf_counter() - started_at
    metadata_path: Path = Path("data/metadata/run.json")
    payload = {
        "discovery": result["discovery"].model_dump(),
        "downloads": [download.model_dump() for download in result["downloads"]],
        "failures": result.get("failures", []),
        "results": [
            {
                "download": item["download"].model_dump(),
                "normalized": item["normalized"].model_dump(by_alias=True),
                "storage": item["storage"].model_dump(),
            }
            for item in result["results"]
        ],
    }
    _write_metadata(payload, metadata_path)
    log_event(
        _LOGGER,
        "cli.run.completed",
        duration_ms=round(elapsed_seconds * 1000, 2),
    )
    _render_run_report(
        result,
        elapsed_seconds=elapsed_seconds,
        download_dir=settings.download.output_dir,
        storage_dir=settings.storage.output_dir,
        metadata_path=metadata_path,
    )
