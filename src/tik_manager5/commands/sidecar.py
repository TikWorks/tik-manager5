"""``tik sidecar``: run the engine as the hub's helper process (JSON-RPC over localhost)."""

from __future__ import annotations

import argparse


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "sidecar",
        help="run the engine for the hub (see docs/source/developers_guide/sidecar_protocol.md)",
        add_help=False,
    )
    parser.add_argument("rest", nargs=argparse.REMAINDER)
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    from tik_manager5.sidecar.serve import run as serve

    return int(serve(args.rest) or 0)
