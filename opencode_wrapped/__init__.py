"""OpenCode Wrapped package entry points."""

from __future__ import annotations

from typing import Optional, Sequence

__version__ = "0.1.0"

__all__ = ["__version__", "cli"]


def cli(argv: Optional[Sequence[str]] = None) -> int:
    """Run the command-line interface without importing it at package import time."""
    from refresh_wrapped import cli as _cli

    return _cli(argv)
