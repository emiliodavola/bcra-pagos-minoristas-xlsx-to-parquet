"""Tests for configuration loading and validation."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from bcra_pagos_minoristas.config import AppConfig, _coerce_env_value, load_config


def test_load_config_raises_for_missing_explicit_path(tmp_path: Path) -> None:
    """Raise FileNotFoundError when an explicitly supplied config is missing."""
    missing = tmp_path / "missing.toml"

    with pytest.raises(FileNotFoundError):
        load_config(missing)


def test_load_config_default_missing_file_uses_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fall back to default values when the implicit bcra.toml does not exist."""
    monkeypatch.chdir(tmp_path)

    config = load_config()

    assert config == AppConfig()


def test_load_config_reads_explicit_file(tmp_path: Path) -> None:
    """Load values from an explicitly supplied TOML file."""
    config_path = tmp_path / "custom.toml"
    config_path.write_text(
        '[download]\noutput_dir = "raw"\nretries = 7\ntimeout_seconds = 12\n',
        encoding="utf-8",
    )

    config = load_config(config_path)

    assert config.download.output_dir == Path("raw")
    assert config.download.retries == 7
    assert config.download.timeout_seconds == 12


def test_load_config_reads_source_api_settings(tmp_path: Path) -> None:
    """Load API URL and timeout settings from the source section."""
    config_path = tmp_path / "source.toml"
    config_path.write_text(
        '[source]\napi_url = "https://search.example.com"\ntimeout_seconds = 12\n',
        encoding="utf-8",
    )

    config = load_config(config_path)

    assert config.source.api_url == "https://search.example.com"
    assert config.source.timeout_seconds == 12


def test_load_config_rejects_unknown_keys(tmp_path: Path) -> None:
    """Reject unknown configuration keys instead of silently ignoring them."""
    config_path = tmp_path / "unknown.toml"
    config_path.write_text(
        '[parser]\nengine = "polars"\nunknown = true\n', encoding="utf-8"
    )

    with pytest.raises(ValidationError):
        load_config(config_path)


@pytest.mark.parametrize(
    ("key", "value"),
    [("retries", "-1"), ("timeout_seconds", "0")],
)
def test_load_config_rejects_invalid_numeric_constraints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str, value: str
) -> None:
    """Reject negative retries and non-positive timeouts."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(f"BCRA__DOWNLOAD__{key.upper()}", value)

    with pytest.raises(ValidationError):
        load_config()


def test_load_config_merges_nested_file_and_env_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Merge nested environment overrides into values loaded from a file."""
    config_path = tmp_path / "bcra.toml"
    config_path.write_text(
        '[download]\noutput_dir = "raw"\nretries = 1\ntimeout_seconds = 15\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("BCRA__DOWNLOAD__RETRIES", "4")

    config = load_config(config_path)

    assert config.download.output_dir == Path("raw")
    assert config.download.retries == 4
    assert config.download.timeout_seconds == 15


def test_load_config_applies_typed_env_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Apply boolean, integer and JSON list environment overrides."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BCRA__SOURCE__MODE", "all")
    monkeypatch.setenv("BCRA__SOURCE__API_URL", "https://search.example.com")
    monkeypatch.setenv("BCRA__SOURCE__TIMEOUT_SECONDS", "7")
    monkeypatch.setenv("BCRA__DOWNLOAD__RETRIES", "5")
    monkeypatch.setenv("BCRA__DOWNLOAD__TIMEOUT_SECONDS", "45")
    monkeypatch.setenv("BCRA__PARSER__ENGINE", "pandas")
    monkeypatch.setenv("BCRA__STORAGE__PARTITION_BY", '["fecha", "concepto"]')
    monkeypatch.setenv(
        "BCRA__NORMALIZATION__ALIASES",
        '{"fecha": ["Fecha Movimiento"]}',
    )

    config = load_config()

    assert config.source.mode == "all"
    assert config.source.api_url == "https://search.example.com"
    assert config.source.timeout_seconds == 7
    assert config.download.retries == 5
    assert config.download.timeout_seconds == 45
    assert config.parser.engine == "pandas"
    assert config.storage.partition_by == ["fecha", "concepto"]
    assert config.normalization.aliases == {"fecha": ["Fecha Movimiento"]}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("true", True),
        ("FALSE", False),
        ("yes", True),
        ("off", False),
        ("-3", -3),
        ("0.5", 0.5),
        ("-2.25", -2.25),
        ('["a", "b"]', ["a", "b"]),
        ('{"a": 1}', {"a": 1}),
        ("[not-json", "[not-json"),
        ("{bad", "{bad"),
        ("polars", "polars"),
    ],
)
def test_coerce_env_value(raw: str, expected: object) -> None:
    """Coerce documented environment override value types."""
    assert _coerce_env_value(raw) == expected
