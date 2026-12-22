"""BCRA payments ETL pipeline package."""

from .cli import app


def main() -> None:
    """Run the command-line application."""
    app()
