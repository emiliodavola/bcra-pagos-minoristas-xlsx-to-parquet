"""Tests for CLI logging configuration."""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd
from typer.testing import CliRunner

from bcra_pagos_minoristas.cli import _configure_cli_logging, app
from bcra_pagos_minoristas.logging_utils import configure_logging


def test_configure_cli_logging_silences_third_party_by_default() -> None:
    """Silence third-party logs by default and restore them with verbose."""
    package_logger = logging.getLogger("bcra_pagos_minoristas")
    httpx_logger = logging.getLogger("httpx")
    httpcore_logger = logging.getLogger("httpcore")
    previous_levels = (
        package_logger.level,
        httpx_logger.level,
        httpcore_logger.level,
    )
    try:
        _configure_cli_logging("INFO", verbose=False)
        assert package_logger.level == logging.WARNING
        assert httpx_logger.level == logging.WARNING
        assert httpcore_logger.level == logging.WARNING

        _configure_cli_logging("INFO", verbose=True)
        assert package_logger.level == logging.INFO
        assert httpx_logger.level == logging.WARNING
        assert httpcore_logger.level == logging.WARNING

        _configure_cli_logging("DEBUG", verbose=True)
        assert package_logger.level == logging.DEBUG
        assert httpx_logger.level == logging.DEBUG
        assert httpcore_logger.level == logging.DEBUG
    finally:
        package_logger.setLevel(previous_levels[0])
        httpx_logger.setLevel(previous_levels[1])
        httpcore_logger.setLevel(previous_levels[2])


def test_configure_logging_sets_package_and_child_effective_level() -> None:
    """Apply the requested level to the package logger and its children."""
    package_logger = logging.getLogger("bcra_pagos_minoristas")
    previous_level = package_logger.level
    try:
        configure_logging("DEBUG")

        assert package_logger.level == logging.DEBUG
        assert (
            logging.getLogger("bcra_pagos_minoristas.pipeline").getEffectiveLevel()
            == logging.DEBUG
        )
    finally:
        package_logger.setLevel(previous_level)


def test_cli_log_level_applies_to_pipeline_loggers(tmp_path: Path, monkeypatch) -> None:
    """Change pipeline module logger levels through the CLI option."""
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    sample_path = raw_dir / "sample.xlsx"
    pd.DataFrame([["Concepto", "Valor"], ["A", 100]]).to_excel(
        sample_path, header=False, index=False
    )
    config_path = tmp_path / "bcra.toml"
    config_path.write_text(
        f'[download]\noutput_dir = "{raw_dir.as_posix()}"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    package_logger = logging.getLogger("bcra_pagos_minoristas")
    previous_level = package_logger.level
    try:
        result = CliRunner().invoke(
            app,
            ["parse", "--config", str(config_path), "--log-level", "WARNING"],
        )

        assert result.exit_code == 0, result.output
        assert (
            logging.getLogger("bcra_pagos_minoristas.pipeline").getEffectiveLevel()
            == logging.WARNING
        )
    finally:
        package_logger.setLevel(previous_level)
