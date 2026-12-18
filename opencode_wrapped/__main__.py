"""Support ``python -m opencode_wrapped``."""

from . import cli


if __name__ == "__main__":
    raise SystemExit(cli())
