"""Tests for dataset storage backends."""

from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from bcra_pagos_minoristas.models import (
    NormalizedDataset,
    StorageRequest,
)
from bcra_pagos_minoristas.storage import store_dataset


def test_storage_writes_parquet(tmp_path) -> None:
    """Write a Parquet dataset under a versioned schema directory."""
    df = pd.DataFrame({"a": [1, 2]})
    dataset = NormalizedDataset(
        sheets={"sheet": df},
        schema_={"sheet": {"a": "int64"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a"}},
        row_counts={"sheet": 2},
        dropped_rows={"sheet": 0},
    )
    request = StorageRequest(
        dataset=dataset,
        output_path=tmp_path,
        format="parquet",
        partition_by=[],
        mode="overwrite",
    )

    result = store_dataset(request)

    sheet_paths = list((tmp_path / "sheet").glob("schema=*/"))
    assert sheet_paths
    assert list(sheet_paths[0].glob("*.parquet"))
    assert result.row_counts["sheet"] == 2


def test_storage_versions_different_schemas(tmp_path) -> None:
    """Store different schemas in separate versioned directories."""
    first = NormalizedDataset(
        sheets={"sheet": pd.DataFrame({"a": [1]})},
        schema_={"sheet": {"a": "int64"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a"}},
        row_counts={"sheet": 1},
        dropped_rows={"sheet": 0},
    )
    second = NormalizedDataset(
        sheets={"sheet": pd.DataFrame({"a": [1], "b": [2]})},
        schema_={"sheet": {"a": "int64", "b": "int64"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a", "b": "b"}},
        row_counts={"sheet": 1},
        dropped_rows={"sheet": 0},
    )

    store_dataset(
        StorageRequest(
            dataset=first,
            output_path=tmp_path,
            format="parquet",
            partition_by=[],
            mode="append",
        )
    )
    store_dataset(
        StorageRequest(
            dataset=second,
            output_path=tmp_path,
            format="parquet",
            partition_by=[],
            mode="append",
        )
    )

    sheet_root = tmp_path / "sheet"
    assert len(list(sheet_root.glob("schema=*"))) == 2


def _read_rows(path: Path) -> int:
    """Count rows across all Parquet files in a dataset directory."""
    files = sorted(path.rglob("*.parquet"))
    table = pa.concat_tables([pq.read_table(file) for file in files])
    return int(table.num_rows)


def test_storage_append_replaces_rows_for_same_source(tmp_path) -> None:
    """Do not duplicate rows when appending the same source again."""
    first = NormalizedDataset(
        sheets={
            "sheet": pd.DataFrame(
                {"a": [1, 2], "source_url": ["https://example.com/a.xlsx"] * 2}
            )
        },
        schema_={"sheet": {"a": "int64", "source_url": "str"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a", "source_url": "source_url"}},
        row_counts={"sheet": 2},
        dropped_rows={"sheet": 0},
    )
    updated = NormalizedDataset(
        sheets={
            "sheet": pd.DataFrame(
                {"a": [1, 2, 3], "source_url": ["https://example.com/a.xlsx"] * 3}
            )
        },
        schema_={"sheet": {"a": "int64", "source_url": "str"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a", "source_url": "source_url"}},
        row_counts={"sheet": 3},
        dropped_rows={"sheet": 0},
    )
    other = NormalizedDataset(
        sheets={
            "sheet": pd.DataFrame(
                {"a": [9], "source_url": ["https://example.com/b.xlsx"]}
            )
        },
        schema_={"sheet": {"a": "int64", "source_url": "str"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a", "source_url": "source_url"}},
        row_counts={"sheet": 1},
        dropped_rows={"sheet": 0},
    )

    for dataset in (first, updated, other):
        result = store_dataset(
            StorageRequest(
                dataset=dataset,
                output_path=tmp_path,
                format="parquet",
                partition_by=[],
                mode="append",
            )
        )

    assert _read_rows(result.paths["sheet"]) == 4


def test_storage_append_replaces_rows_partitioned(tmp_path) -> None:
    """Keep partitioned datasets idempotent when the same source is re-appended."""
    first = NormalizedDataset(
        sheets={
            "sheet": pd.DataFrame(
                {
                    "a": [1, 2],
                    "p": ["x", "y"],
                    "source_url": ["https://example.com/a.xlsx"] * 2,
                }
            )
        },
        schema_={  # type: ignore[call-arg]
            "sheet": {"a": "int64", "p": "str", "source_url": "str"}
        },
        column_mapping={"sheet": {"a": "a", "p": "p", "source_url": "source_url"}},
        row_counts={"sheet": 2},
        dropped_rows={"sheet": 0},
    )
    updated = NormalizedDataset(
        sheets={
            "sheet": pd.DataFrame(
                {
                    "a": [3],
                    "p": ["x"],
                    "source_url": ["https://example.com/a.xlsx"],
                }
            )
        },
        schema_={  # type: ignore[call-arg]
            "sheet": {"a": "int64", "p": "str", "source_url": "str"}
        },
        column_mapping={"sheet": {"a": "a", "p": "p", "source_url": "source_url"}},
        row_counts={"sheet": 1},
        dropped_rows={"sheet": 0},
    )

    for dataset in (first, updated):
        result = store_dataset(
            StorageRequest(
                dataset=dataset,
                output_path=tmp_path,
                format="parquet",
                partition_by=["p"],
                mode="append",
            )
        )

    assert _read_rows(result.paths["sheet"]) == 1


def test_storage_manifest_outside_parquet_dataset(tmp_path) -> None:
    """Write manifest.json outside the dataset directory so readers can open it."""
    df = pd.DataFrame({"a": [1, 2]})
    dataset = NormalizedDataset(
        sheets={"sheet": df},
        schema_={"sheet": {"a": "int64"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a"}},
        row_counts={"sheet": 2},
        dropped_rows={"sheet": 0},
    )
    request = StorageRequest(
        dataset=dataset,
        output_path=tmp_path,
        format="parquet",
        partition_by=[],
        mode="overwrite",
    )

    result = store_dataset(request)

    sheet_path = result.paths["sheet"]
    assert not (sheet_path / "manifest.json").exists()
    table = pq.read_table(sheet_path)
    assert table.num_rows == 2
    manifests = list((tmp_path / "_manifests" / "sheet").glob("schema=*/manifest.json"))
    assert len(manifests) == 1


def test_storage_overwrite_replaces_existing_dataset(tmp_path) -> None:
    """Replace a previous dataset when writing in overwrite mode."""
    first = NormalizedDataset(
        sheets={"sheet": pd.DataFrame({"a": [1, 2]})},
        schema_={"sheet": {"a": "int64"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a"}},
        row_counts={"sheet": 2},
        dropped_rows={"sheet": 0},
    )
    second = NormalizedDataset(
        sheets={"sheet": pd.DataFrame({"a": [3]})},
        schema_={"sheet": {"a": "int64"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a"}},
        row_counts={"sheet": 1},
        dropped_rows={"sheet": 0},
    )

    for dataset in (first, second):
        result = store_dataset(
            StorageRequest(
                dataset=dataset,
                output_path=tmp_path,
                format="parquet",
                partition_by=[],
                mode="overwrite",
            )
        )

    table = pq.read_table(result.paths["sheet"])
    assert table.column("a").to_pylist() == [3]


def test_storage_partitioned_overwrite_writes_hive_partitions(tmp_path) -> None:
    """Write hive partitions when overwriting with partition_by."""
    dataset = NormalizedDataset(
        sheets={"sheet": pd.DataFrame({"a": [1, 2], "p": ["x", "y"]})},
        schema_={"sheet": {"a": "int64", "p": "str"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a", "p": "p"}},
        row_counts={"sheet": 2},
        dropped_rows={"sheet": 0},
    )

    result = store_dataset(
        StorageRequest(
            dataset=dataset,
            output_path=tmp_path,
            format="parquet",
            partition_by=["p"],
            mode="overwrite",
        )
    )

    sheet_path = result.paths["sheet"]
    assert (sheet_path / "p=x").is_dir()
    assert (sheet_path / "p=y").is_dir()
    assert _read_rows(sheet_path) == 2


def test_storage_append_concatenates_without_source_url(tmp_path) -> None:
    """Concatenate rows when appending datasets without a source_url column."""
    first = NormalizedDataset(
        sheets={"sheet": pd.DataFrame({"a": [1, 2]})},
        schema_={"sheet": {"a": "int64"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a"}},
        row_counts={"sheet": 2},
        dropped_rows={"sheet": 0},
    )
    second = NormalizedDataset(
        sheets={"sheet": pd.DataFrame({"a": [3]})},
        schema_={"sheet": {"a": "int64"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a"}},
        row_counts={"sheet": 1},
        dropped_rows={"sheet": 0},
    )

    for dataset in (first, second):
        result = store_dataset(
            StorageRequest(
                dataset=dataset,
                output_path=tmp_path,
                format="parquet",
                partition_by=[],
                mode="append",
            )
        )

    assert _read_rows(result.paths["sheet"]) == 3


def test_storage_append_empty_dataset_preserves_existing_rows(tmp_path) -> None:
    """Keep stored rows when appending an empty dataset with the same schema."""
    first = NormalizedDataset(
        sheets={
            "sheet": pd.DataFrame(
                {"a": [1], "source_url": ["https://example.com/a.xlsx"]}
            )
        },
        schema_={"sheet": {"a": "int64", "source_url": "str"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a", "source_url": "source_url"}},
        row_counts={"sheet": 1},
        dropped_rows={"sheet": 0},
    )
    empty = NormalizedDataset(
        sheets={
            "sheet": pd.DataFrame(
                {
                    "a": pd.Series([], dtype="int64"),
                    "source_url": pd.Series([], dtype="object"),
                }
            )
        },
        schema_={"sheet": {"a": "int64", "source_url": "str"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a", "source_url": "source_url"}},
        row_counts={"sheet": 0},
        dropped_rows={"sheet": 0},
    )

    for dataset in (first, empty):
        result = store_dataset(
            StorageRequest(
                dataset=dataset,
                output_path=tmp_path,
                format="parquet",
                partition_by=[],
                mode="append",
            )
        )

    assert _read_rows(result.paths["sheet"]) == 1


def test_storage_append_promotes_int_to_float_schema(tmp_path) -> None:
    """Promote int64 to double when appending a differently typed dataset."""
    schema_report = {"sheet": {"schema_fingerprint": "shared-columns"}}
    first = NormalizedDataset(
        sheets={
            "sheet": pd.DataFrame(
                {"a": [1, 2], "source_url": ["https://example.com/a.xlsx"] * 2}
            )
        },
        schema_={"sheet": {"a": "int64", "source_url": "str"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a", "source_url": "source_url"}},
        row_counts={"sheet": 2},
        dropped_rows={"sheet": 0},
        schema_report=schema_report,
    )
    second = NormalizedDataset(
        sheets={
            "sheet": pd.DataFrame(
                {"a": [2.5], "source_url": ["https://example.com/b.xlsx"]}
            )
        },
        schema_={"sheet": {"a": "double", "source_url": "str"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a", "source_url": "source_url"}},
        row_counts={"sheet": 1},
        dropped_rows={"sheet": 0},
        schema_report=schema_report,
    )

    for dataset in (first, second):
        result = store_dataset(
            StorageRequest(
                dataset=dataset,
                output_path=tmp_path,
                format="parquet",
                partition_by=[],
                mode="append",
            )
        )

    table = pq.read_table(result.paths["sheet"])
    assert table.schema.field("a").type == pa.float64()
    assert sorted(table.column("a").to_pylist()) == [1.0, 2.0, 2.5]
    assert _read_rows(result.paths["sheet"]) == 3


def test_storage_append_promotes_schema_while_replacing_same_source(
    tmp_path,
) -> None:
    """Replace rows for the same source even when the schema is promoted."""
    schema_report = {"sheet": {"schema_fingerprint": "shared-columns"}}
    first = NormalizedDataset(
        sheets={
            "sheet": pd.DataFrame(
                {"a": [1, 2], "source_url": ["https://example.com/a.xlsx"] * 2}
            )
        },
        schema_={"sheet": {"a": "int64", "source_url": "str"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a", "source_url": "source_url"}},
        row_counts={"sheet": 2},
        dropped_rows={"sheet": 0},
        schema_report=schema_report,
    )
    updated = NormalizedDataset(
        sheets={
            "sheet": pd.DataFrame(
                {"a": [2.5], "source_url": ["https://example.com/a.xlsx"]}
            )
        },
        schema_={"sheet": {"a": "double", "source_url": "str"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a", "source_url": "source_url"}},
        row_counts={"sheet": 1},
        dropped_rows={"sheet": 0},
        schema_report=schema_report,
    )

    for dataset in (first, updated):
        result = store_dataset(
            StorageRequest(
                dataset=dataset,
                output_path=tmp_path,
                format="parquet",
                partition_by=[],
                mode="append",
            )
        )

    table = pq.read_table(result.paths["sheet"])
    assert table.schema.field("a").type == pa.float64()
    assert table.column("a").to_pylist() == [2.5]
    assert _read_rows(result.paths["sheet"]) == 1


def test_storage_append_rejects_incompatible_schema_change(tmp_path) -> None:
    """Raise a clear error when incoming and existing schemas are incompatible."""
    schema_report = {"sheet": {"schema_fingerprint": "shared-columns"}}
    first = NormalizedDataset(
        sheets={
            "sheet": pd.DataFrame(
                {"a": ["text"], "source_url": ["https://example.com/a.xlsx"]}
            )
        },
        schema_={"sheet": {"a": "str", "source_url": "str"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a", "source_url": "source_url"}},
        row_counts={"sheet": 1},
        dropped_rows={"sheet": 0},
        schema_report=schema_report,
    )
    second = NormalizedDataset(
        sheets={
            "sheet": pd.DataFrame(
                {"a": [1], "source_url": ["https://example.com/b.xlsx"]}
            )
        },
        schema_={"sheet": {"a": "int64", "source_url": "str"}},  # type: ignore[call-arg]
        column_mapping={"sheet": {"a": "a", "source_url": "source_url"}},
        row_counts={"sheet": 1},
        dropped_rows={"sheet": 0},
        schema_report=schema_report,
    )
    for dataset in (first,):
        store_dataset(
            StorageRequest(
                dataset=dataset,
                output_path=tmp_path,
                format="parquet",
                partition_by=[],
                mode="append",
            )
        )

    with pytest.raises(ValueError, match="Incompatible schemas"):
        store_dataset(
            StorageRequest(
                dataset=second,
                output_path=tmp_path,
                format="parquet",
                partition_by=[],
                mode="append",
            )
        )
