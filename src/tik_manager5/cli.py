"""The ``tik`` command line.

Each subcommand lives in its own module under ``tik_manager5.commands`` (see that package's
docstring); this module only builds the parser and dispatches.
"""

from __future__ import annotations

import argparse
import sys

from tik_manager5 import __version__
from tik_manager5.commands import command_modules
from tik_manager5.commands._common import CommandError
from tik_manager5.core.errors import PermissionDenied


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tik", description="Tik Manager 5")
    parser.add_argument("--version", action="version", version=f"tik {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="<command>")
    for module in command_modules():
        module.register(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["import-tm4"]:
        # These commands own their parsers; pass everything through untouched.
        from tik_manager5.importers.tm4.cli import run_import

        return run_import(argv[1:])
    if argv[:1] == ["sidecar"]:
        from tik_manager5.sidecar.serve import run as serve

        return int(serve(argv[1:]) or 0)
    parser = build_parser()
    args = parser.parse_args(argv)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return 0
    try:
        return int(func(args) or 0)
    except CommandError as exc:
        print(f"tik: error: {exc}", file=sys.stderr)
        return exc.code
    except PermissionDenied as exc:  # the access mode refused it (decision 0013)
        print(f"tik: error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
