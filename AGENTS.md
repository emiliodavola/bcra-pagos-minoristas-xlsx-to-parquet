# AGENTS.md

Guidance for coding agents working on this repository.

## Project overview

`bcra-pagos-minoristas` is a Python ETL pipeline that discovers, downloads,
parses, normalizes and stores XLSX files published by the BCRA (Central Bank of Argentina)
as analytics-ready Parquet (or Delta Lake) datasets.

Pipeline: **Discovery -> Download -> Parse -> Normalize -> Storage**.

## Requirements and tooling

- Python **3.12+** (pinned in `.python-version` and `pyproject.toml`).
- Use **uv** for dependency management and command execution. Avoid `pip`/`venv`.
- Console script: `bcra-pagos-minoristas = bcra_pagos_minoristas:main`.

Common commands:

```bash
uv sync
uv run python -m pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy src/ tests/
```

CI runs tests on Python 3.12 through 3.15 on Ubuntu and Windows, and runs
`ruff check`, `ruff format --check` and `mypy` as required checks on Python 3.12
(Ubuntu). Ruff covers linting, import sorting (`I`) and formatting.

The functional contracts for each stage live in `specs/` (`001-discovery.md` through
`009-ingestion-tables.md`), including CLI behavior (`006-cli.md`), configuration (`007-config.md`)
and testing expectations (`008-testing.md`).

## Architecture

| File | Responsibility |
|------|----------------|
| `src/bcra_pagos_minoristas/config.py` | TOML + `BCRA__*` env config loading into Pydantic models (`bcra.toml`). |
| `discovery.py` | Scrapes candidate XLSX links from the BCRA index/publication pages; fallback to the BCRA search API; picks/orders candidates by version. |
| `download.py` | Streaming HTTP downloads with retries, SHA-256 verification, atomic replace and cache reuse. |
| `parser.py` | Workbook parsing with multi-row header detection and Polars/Pandas outputs. |
| `normalization.py` | snake_case/ASCII columns, alias mapping, date normalization, trailing blank row cleanup. |
| `storage.py` | Writes Parquet (snappy) or Delta datasets under `data/curated/<sheet>/schema=<fingerprint>/`, plus manifests. |
| `pipeline.py` | Stage orchestration: `run_fetch`, `run_parse`, `run_build`, `run_all`, ingestion metadata. |
| `cli.py` | Typer CLI commands `fetch`, `parse`, `build`, `run`; writes JSON metadata to `data/metadata/`. |
| `models.py` | Pydantic models and result types. |
| `utils.py` | `is_blank` helper. |
| `logging_utils.py` | JSON structured logging and `timed` decorator. |

## Data and configuration contracts

- Config file: `bcra.toml` (override path with `--config PATH`). Environment overrides use the
  `BCRA__` prefix with `__` separating nested keys (e.g. `BCRA__PARSER__ENGINE`).
- Default directories: `data/raw` (downloads), `data/curated` (datasets), `data/metadata` (JSON metadata).
  The whole `data/` directory is gitignored and must never be committed.
- Source modes: `latest` (default) or `all`.
- Parser engines: `polars` (default) or `pandas`.
- Storage formats: `parquet` (default) or `delta` (`deltalake` is optional and not a declared dependency).
  Parquet uses snappy compression and supports partitioning/append; schemas must remain consistent
  (`specs/005-storage.md`).
- Storage modes: `append` (default) or `overwrite`. `source.mode="all"` is incompatible with
  `storage.mode="overwrite"`.
- Column names are normalized to lowercase snake_case without accents, deduplicated deterministically
  (`specs/004-normalization.md`).
- Date normalization: dates are normalized to UTC; a `fecha` column is renamed to `fecha_original`
  and a canonical `fecha` (month start) is added. Numeric/null values are sanitized consistently.
  If both `fecha` and `fecha_original` already exist, normalization raises.
- Ingestion metadata columns appended to every normalized sheet: `ingested_at`, `source_url`,
  `source_sha256`, `source_version`. Normalization rejects sheets that already contain them.
- Dataset layouts are versioned by schema fingerprint: `<output_dir>/<safe_sheet_name>/schema=<fingerprint>/`.
- Metadata JSON files (`fetch.json`, `parse.json`, `build.json`, `run.json`) are regenerable and not versioned.

## Branching and delivery

- `main` is the only long-lived branch.
- Use short-lived branches: `feature/<name>`, `fix/<name>`, `chore/<name>`, `docs/<name>`.
- Do not reintroduce a `dev` branch. Delete short-lived branches after integration.
- Do not commit unless explicitly requested. Do not push, open PRs or delete remote branches
  without explicit user authorization for the remote operation.

## GitHub templates

- **Issues:** Every GitHub issue MUST be created with the repository templates in
  `.github/ISSUE_TEMPLATE/`: `bug_report.md` for bugs and `feature_request.md` for features or
  enhancements. Blank issues are disabled. Fill every section, keep the template title prefix and
  label, and set an **assignee** before opening the issue.
- **Pull requests:** Every pull request MUST use `.github/pull_request_template.md` and preserve
  its sections and checklists. Link the issue (`Closes #N`), complete the Type, Compatibility
  impact, Documentation and Checks sections honestly, and set an assignee.
- Do not bypass, delete, or replace these templates with free-form text.

## Documentation language

- `README.md` is the primary README and must be written in **English**.
- `README.es.md` is the secondary README and must be written in **Spanish**.
- `CONTRIBUTING.md` must be written in **English**.
- Keep both READMEs in sync when changing installation, configuration, usage or outputs.
- Code, identifiers, comments, commit messages, tests and technical docs default to English.

## Code style

- **Google-style docstrings are mandatory for absolutely everything**: every module, package,
  class, exception, function, method (including `__init__`), nested/private helper and test.
  The first line is an imperative summary; include `Args:`, `Returns:` and `Raises:` sections
  whenever they apply. No symbol or file may be left undocumented.
- `pyproject.toml` enforces this policy through Ruff `D` (pydocstyle) rules with
  `[tool.ruff.lint.pydocstyle] convention = "google"`.

```python
def download_file(request: DownloadRequest) -> DownloadResult:
    """Download a file into the configured output directory.

    Args:
        request: Description of the file to download.

    Returns:
        The download result with size, checksum and timestamps.

    Raises:
        ValueError: If the URL has no filename or the checksum mismatches.
    """
```

- **Explicit annotated assignments**: every variable, constant, attribute and module-level
  declaration must follow `name: type = value` with an initial value (for example
  `retries: int = 3`, `paths: dict[str, Path] = {}`, `_LOGGER: logging.Logger = get_logger(__name__)`).
  Do not rely on inferred types (`items = []`) and do not use bare annotations without a value
  (`value: int`). Function parameters use `name: type` and defaults as `name: type = value`.
  This rule is mandatory even where linters cannot enforce it automatically.

## Testing rules

- Tests must be deterministic and offline. Never hit live BCRA endpoints; use
  `httpx.MockTransport` and local fixtures (`tests/conftest.py`).
- Include golden snapshots for Parquet output when changing storage output (`specs/008-testing.md`).
- Use `tmp_path` for all outputs. Do not write into the repository's `data/` directory from tests
  (verify any new test config overrides `download.output_dir`, `storage.output_dir` and metadata paths).
- Bug fixes should come with a regression test that fails before the fix.
- Fast check before closing work: `uv run python -m pytest`.

## Known pitfalls to avoid

- Do not include `NormalizedDataset.sheets` when serializing metadata JSON in the CLI; DataFrames
  are stringified into huge, useless payloads. Serialize only schema/mapping/counts/paths.
- Do not write `manifest.json` inside a Parquet dataset directory: readers such as
  `pyarrow.parquet.read_table(schema_dir)` fail when a non-Parquet file is present. Keep manifests
  outside the data directory or in a dedicated metadata location.
- `run_fetch` skips failed downloads; downstream code must pair each download result with its
  originating candidate rather than pairing by list index.
- Temporary download files must be cleaned up on any failure path.
- Keep repeated ingestion idempotent: `source.mode="all"` + `storage.mode="append"` re-appends
  previously ingested rows on each run.
- `--log-level` must affect all pipeline module loggers, not only the CLI logger.
- `load_config` should not silently ignore an explicitly supplied missing `--config` path.
- Discovery should not treat substring host checks (`"bcra.gob.ar" in url`) as host validation,
  and a single failing publication page must not abort the whole discovery.
- Do not swallow download failures in the CLI without a non-zero exit or explicit warning.
