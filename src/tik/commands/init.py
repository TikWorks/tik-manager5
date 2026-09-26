"""``tik init <project_root> --name NAME``: create the metadata folder and the project record."""

from __future__ import annotations

import argparse
import socket
from pathlib import Path

from tik.commands._common import (
    CommandError,
    add_project_arguments,
    cli_principal,
    metadata_root,
)
from tik.engine import Engine


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "init", help="create a project", description="Create <project_root>/.tik and a project."
    )
    add_project_arguments(parser)
    parser.add_argument("--name", required=True, help="the project's display name")
    parser.add_argument("--user", help="principal id to write as (default: $TIK_USER or login)")
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    root = Path(args.project_root)
    meta = metadata_root(args)
    if not args.name.strip():
        raise CommandError("--name must not be empty")
    root.mkdir(parents=True, exist_ok=True)
    meta.mkdir(parents=True, exist_ok=True)
    engine = Engine.open(
        root, cli_principal(args.user), metadata_root=meta, host=socket.gethostname()
    )
    existing = list(engine.store.iter_records("project"))
    if existing:
        names = ", ".join(f"{p.body.get('name', '')!r} ({p.id})" for p in existing)
        raise CommandError(f"{meta} already holds a project: {names}")
    project = engine.create_project(args.name)
    print(f"Created project {args.name!r} ({project.id})")
    print(f"  metadata: {meta}")
    print(f"  written as: {engine.store.actor}")
    return 0
