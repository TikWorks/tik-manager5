"""``tik import-tm4 <tm4_path>``: one-way import of a Tik Manager 4 project."""

from __future__ import annotations

import argparse


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "import-tm4",
        help="import a Tik Manager 4 project (run with --dry-run first)",
        description="Import a Tik Manager 4 project into TM5. Options are listed by "
        "`tik import-tm4 --help`.",
        add_help=False,
    )
    parser.add_argument("rest", nargs=argparse.REMAINDER)
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    from tik_manager5.importers.tm4.cli import run_import

    return run_import(args.rest)
