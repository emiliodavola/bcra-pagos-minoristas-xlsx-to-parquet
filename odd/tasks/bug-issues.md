# Bug issues batch

Objective: fix every open GitHub issue labeled `bug` and open one PR per issue.
Branch strategy: one short-lived `fix/<issue>-<slug>` branch from `main` per issue; PR targets `main`.
Test runner: `uv run python -m pytest` (offline, deterministic); lint `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src/ tests/`.

## Specs

- S1 (#16): Store `manifest.json` outside the Parquet dataset directory so `pq.read_table(dataset_dir)` works.
- S2 (#17): CLI metadata JSON must exclude `sheets`; serialize schema, mapping, counts, schema report and storage paths only.
- S3 (#18): `run_all` must pair each download with its originating candidate by identity, not list position, when a download fails.
- S4 (#19): Repeated runs with `source.mode=all` and `storage.mode=append` must not duplicate previously ingested rows (idempotent append per source).
- S5 (#20): Header/column deduplication must never emit duplicate names when generated suffixes collide with existing natural names, in parser and normalization.
- S6 (#21): Failed/interrupted downloads must not leak temporary files in `output_dir`.
- S7 (#22): A failing publication page must be logged and skipped without aborting discovery; bound the number of publication pages crawled.
- S8 (#23): `--log-level` must configure all pipeline module loggers (package root logger), not only the CLI logger.
- S9 (#24): `run_build` must preserve source provenance when supplied and return one stable result shape.
- S10 (#25): Track failed downloads in the fetch result; CLI `fetch` must exit non-zero when every requested download fails.
- S11 (#26): Parser must close `ExcelFile` and must not drop legitimate trailing rows (single-column sheets, single-value rows in populated columns).
- S12 (#27): `load_config` must raise for an explicitly supplied missing `--config`, forbid unknown keys, constrain numeric fields, and coerce documented `BCRA__*` env override types (booleans, ints, floats, lists/JSON).

## Tasks

- T1 S1 (#16) branch `fix/16-manifest-outside-dataset`; PR #44; done (accb6ff)
- T2 S2 (#17) branch `fix/17-cli-metadata-no-sheets`; PR #54; done (120e49b)
- T3 S3 (#18) branch `fix/18-pair-downloads-candidates`; PR #52; done (851122a)
- T4 S4 (#19) branch `fix/19-idempotent-append`; PR #55; done (c4f720f)
- T5 S5 (#20) branch `fix/20-unique-column-names`; PR #48; done (f09ade2)
- T6 S6 (#21) branch `fix/21-download-temp-cleanup`; PR #45; done (596854c)
- T7 S7 (#22) branch `fix/22-discovery-publication-failures`; PR #46; done (1aa524e)
- T8 S8 (#23) branch `fix/23-log-level-package`; PR #50; done (32dd0ec)
- T9 S9 (#24) branch `fix/24-run-build-provenance-shape`; PR #53; done (16a90f4)
- T10 S10 (#25) branch `fix/25-fetch-failure-exit`; PR #51; done (d5229e2)
- T11 S11 (#26) branch `fix/26-parser-trailing-rows-close`; PR #49; done (a5555ed)
- T12 S12 (#27) branch `fix/27-config-validation-env`; PR #47; done (455f22c)

## Log

- L1: "implementá todos los issues de tipo bug, un PR por issue"
- Evidence: all 12 branches built from `main`; targeted and full local suites passed; Ruff lint/format passed; PR CI lint + test passed (PR #55 pending at last check).
