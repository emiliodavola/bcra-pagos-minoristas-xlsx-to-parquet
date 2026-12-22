# Testing, CI and security issues batch

Objective: resolve every open GitHub issue labeled `testing`, `ci` or `security` with one PR per issue.
Branch strategy: one short-lived branch from `main` per issue; PR targets `main`. Every issue and PR uses the templates in `.github/` (`.github/ISSUE_TEMPLATE/` and `.github/pull_request_template.md`), sets an assignee, and links the issue with `Closes #N`.
Test runner: `uv run python -m pytest` (offline, deterministic); checks `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src/ tests/`, and `uv run pre-commit run --all-files`.

## Specs

- S1 (#30, `testing`): Tests must never write into the repository `data/` directory. `TestRunFetchIntegration` and every test that performs downloads or writes must override `download.output_dir`, `storage.output_dir` and metadata paths to `tmp_path` or `temp_dir`; add a conftest guard that fails if tests write under the repository `data/`.
- S2 (#28, `security`): Discovery and download must enforce explicit boundaries: parse hosts with `urlparse(...).hostname` and validate against an allowlist/suffix rule; restrict publication links and redirects to allowed hosts; enforce a maximum download size and a content-type/extension check; reject empty, `.`, `..` or suspicious target filenames. Cover every boundary with offline `httpx.MockTransport` tests.
- S3 (#32, `testing`): Add deterministic, offline tests for CLI commands and metadata output, config loading (`--config`, missing path, `BCRA__*` env overrides, invalid/unknown keys), download retry/backoff and temp-file cleanup, discovery API fallback (`_discover_via_api`) and per-publication failures, storage `append` vs `overwrite`, partitioned writes and dataset readability with manifests, and Polars date normalization/duplicate-column edge cases.
- S4 (#31, `ci`): CI must work as configured: generate `coverage.xml` (or remove the coverage upload), keep actions on current versions, use a single Ruff lint/format toolchain, and make `mypy src/ tests/` blocking once the existing typing errors in `tests/test_pipeline.py` are fixed. Verify the current workflow state: actions are already at `@v7` and black/isort are already absent, so the remaining gaps are coverage and non-blocking mypy.

## Tasks

### Phase 1 — Test isolation

- T1 S1 (#30) branch `fix/30-test-data-isolation`; done (e83d3a5)
  - Update `tests/conftest.py` `config` fixture and every default `AppConfig()` use in `tests/test_pipeline.py` to point `download.output_dir`, `storage.output_dir` and metadata paths to `tmp_path`/`temp_dir`.
  - Add a conftest guard that fails when tests create files under the repository `data/`.
  - Acceptance: `uv run python -m pytest` leaves the repository `data/` unchanged and `data/raw/test-2024-05.xlsx` is not created.

### Phase 2 — Security boundaries

- T2 S2 (#28) branch `fix/28-download-security-boundaries`; done (eec1291, 8c04ba3)
  - Discovery: validate `source_url` and publication links with `urlparse(...).hostname` allowlist/suffix rules; skip disallowed links.
  - Download: restrict redirects to allowed hosts, enforce maximum size and content-type/extension checks, and validate target filenames.
  - Add offline `httpx.MockTransport` tests for each rejection path; update `specs/001-discovery.md` and `specs/002-download.md` if contracts change.
  - Risk: high (security boundary); run an independent verifier after the change's own focused tests.
  - Acceptance: spoofed hosts, cross-host links/redirects, oversized bodies, wrong content types and unsafe filenames are rejected by tests.

### Phase 3 — Test coverage

- T3 S3 (#32) branch `fix/32-test-coverage-gaps`; done (6521cf2)
  - CLI: cover `fetch`, `parse`, `build`, `run` output and metadata serialization (`build.json`, `run.json` exclude `sheets`), plus failure exit codes.
  - Config: cover explicit missing `--config`, unknown keys, numeric validation and `BCRA__*` env type coercion.
  - Download/discovery: cover retry/backoff, temp cleanup, `_discover_via_api` fallback, per-publication failures, and the host/link/redirect/size boundaries from S2.
  - Storage: cover `append` vs `overwrite`, partitioned writes, dataset readability with external manifests and schema fingerprint behavior.
  - Parser/normalization: cover Polars date edge cases, duplicate-column collisions, trailing rows and ingestion metadata rejection.
  - Acceptance: every listed behavior has deterministic offline tests using `httpx.MockTransport` and `tmp_path`, and the suite passes under S1 isolation.

### Phase 4 — CI

- T4 S4 (#31) branch `chore/31-ci-coverage-mypy`; done (d9f164e, a9320cf)
  - Add `--cov-report=xml` to the pytest step (or remove the Codecov upload); verify the coverage upload succeeds.
  - Fix the mypy errors in `tests/test_pipeline.py` (dict configs vs Pydantic models, invalid `engine` literal), then remove `continue-on-error: true` from the `mypy` step in `.github/workflows/lint.yml`.
  - Confirm actions stay on current major versions and that only Ruff handles lint/format; record the verification in the PR.
  - Acceptance: CI produces a working coverage artifact, lint/format pass, and mypy fails the job on type errors.

## Log

- L1: "quiero que agregues a AGENTS.md la obligacion de usar los templates de .github/ además armate el roadmap para implementar los issues tipo testing, ci y security"
- L2: Planning evidence (2026-12-22): open issues labeled `testing`/`ci`/`security` are #30, #31, #32 and #28. Local suite: 75 passed, total coverage 86% (discovery 79%, parser 78%, download 85%, storage 85%). `mypy src/ tests/` reports 15 errors in `tests/test_pipeline.py`. Tests currently create `data/raw/test-2024-05.xlsx`. Workflows already use `@v7` actions and no black/isort steps. Phase order: #30 first to guarantee test isolation, #28 before #32 so new tests pin the security boundaries, #31 last so blocking mypy sees the final code.
- L3: #30 implemented on `fix/30-test-data-isolation`: autouse `guard_repository_data_dir` in `tests/conftest.py`, isolated `config` fixture and `TestRunFetchIntegration.test_run_fetch_discovers_and_downloads` to `tmp_path`; observed RED (guard caught `data/raw/test-2024-05.xlsx`) then GREEN (75 passed, Ruff and pre-commit pass); commit e83d3a5.
- L4: #28 implemented on `fix/28-download-security-boundaries`: shared host/redirect validation in `security.py`; discovery host/link/redirect/API restrictions; download redirect, size, content-type and filename checks; specs updated. Independent verifier PASS; advisories addressed with invalid Windows filename characters and extra boundary tests. 100 tests pass, Ruff and pre-commit pass; commits eec1291 and 8c04ba3.
- L5: #32 implemented on `fix/32-test-coverage-gaps`: added offline tests for CLI fetch/parse metadata, nested config merge and invalid JSON-like env values, download retry/backoff/exhaustion and checksum temp cleanup, discovery API fallback failure/publication skip and version extraction, storage overwrite/partitioned overwrite/no-source_url/empty append, and Polars Date/Utf8/ambiguous/empty normalization cases. 126 tests pass; total coverage 91% (cli 100%, config 99%, normalization 98%, discovery 95%, download 90%, storage 89%); Ruff and pre-commit pass; commit 6521cf2.
- L6: #31 implemented on `chore/31-ci-coverage-mypy`: pytest now writes `coverage.xml` for Codecov, mypy is blocking in `lint.yml`, and the 15 test typing errors are fixed with typed `DownloadConfig`/`StorageConfig`/`SourceConfig` models. Actions are already on `@v7` and only Ruff handles lint/format. Verified `coverage.xml` generation, `mypy src/ tests/` clean (24 files), 126 tests pass, Ruff and pre-commit pass; commit d9f164e.
- L7: CI test matrix extended to Python 3.12-3.15 on `ubuntu-latest` and `windows-latest` with `fail-fast: false`; `UV_PYTHON` forces the requested version despite `.python-version` being pinned to 3.12. Coverage upload runs only on Ubuntu 3.12. Verified dependency sync and 126 tests on Windows Python 3.15.2; commit a9320cf.
