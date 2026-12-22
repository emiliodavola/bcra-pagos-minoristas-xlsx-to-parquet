# Contributing

Thanks for your interest in contributing.

## Getting started

1. Install dependencies with `uv sync`.
2. Run the test suite with `uv run python -m pytest`.
3. Keep changes small and focused.

## General guidelines

- Tests must be deterministic and use local fixtures.
- Do not rely on live endpoints to validate changes.
- Preserve the existing configuration and pipeline structure.
- If you add a new dataset, document its behavior and outputs.

## Before opening a pull request

- Verify that `README.md` and `README.es.md` remain accurate and in sync.
- Make sure the CLI and metadata format are not broken.
- Include tests for any behavior change.
- Run `uv run ruff check .`, `uv run ruff format --check .` and `uv run pre-commit run --all-files`.

## Style

- Follow the existing repository style and the conventions in `AGENTS.md`.
- Prefer small, traceable, easy-to-review changes.
