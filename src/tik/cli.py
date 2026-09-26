"""The ``tik`` command line."""

from __future__ import annotations

import argparse

from tik import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tik", description="Tik Manager 5")
    parser.add_argument("--version", action="version", version=f"tik {__version__}")
    parser.parse_args(argv)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
