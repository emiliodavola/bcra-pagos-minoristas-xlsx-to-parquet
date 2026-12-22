"""Configuration loading from TOML files and environment variables."""

from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _StrictConfigModel(BaseModel):
    """Base configuration model that rejects unknown keys."""

    model_config = ConfigDict(extra="forbid")


class SourceConfig(_StrictConfigModel):
    """Configuration for the BCRA source discovery stage."""

    url: str = "https://www.bcra.gob.ar"
    match_rules: list[str] = Field(default_factory=lambda: [r"\.xlsx$"])
    mode: Literal["latest", "all"] = "latest"
    api_url: str = "https://svc-index.bcra.gob.ar"
    timeout_seconds: int = Field(default=30, gt=0)


class DownloadConfig(_StrictConfigModel):
    """Configuration for downloading discovered files."""

    output_dir: Path = Path("data/raw")
    retries: int = Field(default=3, ge=0)
    timeout_seconds: int = Field(default=30, gt=0)


class ParserConfig(_StrictConfigModel):
    """Configuration for workbook parsing."""

    engine: Literal["polars", "pandas"] = "polars"


class NormalizationConfig(_StrictConfigModel):
    """Configuration for column normalization and aliases."""

    aliases: dict[str, list[str]] = Field(default_factory=dict)


class StorageConfig(_StrictConfigModel):
    """Configuration for dataset storage."""

    format: Literal["parquet", "delta"] = "parquet"
    output_dir: Path = Path("data/curated")
    partition_by: list[str] = Field(default_factory=list)
    mode: Literal["append", "overwrite"] = "append"


class AppConfig(_StrictConfigModel):
    """Top-level application configuration grouped by pipeline stage."""

    source: SourceConfig = Field(default_factory=SourceConfig)
    download: DownloadConfig = Field(default_factory=DownloadConfig)
    parser: ParserConfig = Field(default_factory=ParserConfig)
    normalization: NormalizationConfig = Field(default_factory=NormalizationConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)


def load_config(path: Path | None = None) -> AppConfig:
    """Load configuration from TOML and apply environment overrides.

    Args:
        path: Optional path to the TOML configuration file.

    Returns:
        The validated application configuration.

    Raises:
        FileNotFoundError: If an explicitly supplied configuration path is missing.
    """
    if path is not None and not path.exists():
        raise FileNotFoundError(f"Configuration file not found: {path}")
    config_path = path or Path("bcra.toml")
    data: dict[str, Any] = {}
    if config_path.exists():
        data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    data = _deep_merge(data, _env_overrides())
    return AppConfig.model_validate(data)


def _env_overrides(prefix: str = "BCRA__") -> dict[str, Any]:
    """Collect nested configuration overrides from environment variables.

    Args:
        prefix: Environment variable prefix that marks override variables.

    Returns:
        A nested dictionary with coerced override values.
    """
    overrides: dict[str, Any] = {}
    for key, value in os.environ.items():
        if not key.startswith(prefix):
            continue
        path = key[len(prefix) :].lower().split("__")
        if not path:
            continue
        cursor = overrides
        for segment in path[:-1]:
            cursor = cursor.setdefault(segment, {})
        cursor[path[-1]] = _coerce_env_value(value)
    return overrides


def _coerce_env_value(value: str) -> Any:
    """Convert an environment variable value to a basic Python type.

    Args:
        value: Raw environment variable value.

    Returns:
        A boolean, integer, float, parsed JSON value or the original string.
    """
    stripped: str = value.strip()
    lowered: str = stripped.lower()
    if lowered in {"true", "yes", "on"}:
        return True
    if lowered in {"false", "no", "off"}:
        return False
    if stripped.startswith(("[", "{")):
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            pass
    try:
        return int(stripped)
    except ValueError:
        pass
    try:
        return float(stripped)
    except ValueError:
        pass
    return value


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge two dictionaries without mutating the inputs.

    Args:
        base: Base configuration dictionary.
        override: Dictionary whose values take precedence.

    Returns:
        A new merged dictionary.
    """
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged
