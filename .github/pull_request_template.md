## What this changes

<!-- Two or three lines. What changed and why. Link the spec in specs/, issue, or AGENTS.md section involved. -->

Closes #

## Type

- [ ] Documentation or specs
- [ ] Tooling, configuration, or environment
- [ ] Discovery or download
- [ ] Parser or normalization
- [ ] Storage (Parquet / Delta Lake)
- [ ] CLI or pipeline behavior
- [ ] Tests or CI

## Compatibility impact

- [ ] This change does **not** alter `bcra.toml`, `BCRA__*` overrides, CLI flags, storage layout, or metadata schemas.
- [ ] Configuration, CLI, storage layout, or metadata changes are documented and tested.
- [ ] Storage changes keep schema fingerprinting and Parquet compatibility (`specs/005-storage.md`).
- [ ] Normalization and date-rule changes are covered by tests (`specs/004-normalization.md`).
- [ ] Repeated ingestion remains idempotent.

## Documentation

- [ ] `README.md` is updated and in sync with `README.es.md` when user-visible behavior changes.
- [ ] Relevant `specs/` and `AGENTS.md` conventions are updated when contracts change.
- [ ] No stale "current state" claim remains: docs match the code.

## Checks

- [ ] The pull request has an assignee.
- [ ] `uv sync` / `uv lock` is up to date if dependencies changed.
- [ ] `uv run ruff check .`
- [ ] `uv run ruff format --check .`
- [ ] `uv run mypy src/ tests/` (currently non-blocking in CI)
- [ ] `uv run pytest`
- [ ] `uv run pre-commit run --all-files` (includes gitleaks) on a feature/fix branch.
- [ ] No secrets, tokens, or credentials in the diff.
- [ ] Commits are on a `feature/<name>` or `fix/<name>` branch (never `main`) and are reviewable work units.
- [ ] Docs and tests updated alongside the behavior.

## Notes for the reviewer

<!-- Where should a reader look first? Any open question or known limitation? -->
