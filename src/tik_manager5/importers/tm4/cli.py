"""``tik import-tm4``: the command-line hook the ``tik`` CLI calls."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from tik_manager5.importers.tm4.importer import TM4Importer
from tik_manager5.store.port import StorePort

__all__ = ["run_import", "build_parser"]


def build_parser(prog: str = "tik import-tm4") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog, description="Import a Tik Manager 4 project into TM5 (one way)."
    )
    parser.add_argument("tm4_path", help="TM4 project root (the folder holding tikDatabase)")
    parser.add_argument(
        "--database",
        help="TM4 tikDatabase folder when it is not <project>/tikDatabase "
        "(a TM4 commons folder holding users.json is also accepted here)",
    )
    parser.add_argument("--commons", help="TM4 commons folder with users.json")
    parser.add_argument(
        "--dry-run", action="store_true", help="report what would be imported; write nothing"
    )
    parser.add_argument(
        "--metadata-root",
        help="TM5 metadata root to write into (default: <tm4_path>/.tik)",
    )
    parser.add_argument("--principal", help="who is importing (default: the OS user)")
    return parser


def _open_file_store(root: Path, actor: str) -> StorePort:
    from tik_manager5.store.fs import FileStore

    return FileStore(root, actor)


def _read_file_store(root: Path, actor: str) -> StorePort:
    """The store for a dry run: its scans write no packs, so nothing lands on disk."""
    from tik_manager5.store.fs import FileStore

    return FileStore(root, actor, write_packs=False)


def run_import(
    argv: list[str] | None = None,
    *,
    store_factory: Callable[[Path, str], StorePort] | None = None,
    out=None,
) -> int:
    """Run the importer from command-line arguments. Returns a process exit code.

    ``store_factory(metadata_root, actor)`` opens the target store; it defaults to
    ``tik_manager5.store.fs.FileStore``. Exit codes: 0 done, 1 import finished with errors,
    2 nothing to import.
    """
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    importer = TM4Importer(args.tm4_path, args.database, commons=args.commons)
    # The importing person is this login (read from the OS, never USERNAME; TM5-123).
    principal = args.principal or _login()
    root = Path(args.metadata_root) if args.metadata_root else Path(args.tm4_path) / ".tik"

    if args.dry_run:
        # Against the store an earlier import wrote, so a re-import reports only what is
        # new. A fresh project has no file store yet: plan without one and create nothing.
        # An injected store is always read; the folder check only guards the file store.
        if store_factory:
            store = store_factory(root, principal)
        else:
            store = _read_file_store(root, principal) if root.is_dir() else None
        report = importer.plan(store)
        print(report.format(), file=out)
        return 2 if not report.counts else 0

    store = (store_factory or _open_file_store)(root, principal)
    result = importer.apply(store, principal)
    created = ", ".join(f"{k}: {v}" for k, v in sorted(result.created.items())) or "nothing"
    skipped = sum(result.skipped.values())
    print(f"Imported into {root.as_posix()}: {created}", file=out)
    if skipped:
        print(f"Already imported, skipped: {skipped}", file=out)
    for problem in result.problems:
        print(f"  {problem}", file=out)
    binding = _bind(Path(args.tm4_path), root, principal, importer)
    if binding:
        print(f"Studio: {binding}", file=out)
    return 1 if any(p.severity == "error" for p in result.problems) else 0


def _login() -> str:
    from tik_manager5.engine.identity import os_login

    return os_login()


def _bind(project_root: Path, metadata_root: Path, principal: str, importer) -> str:
    """Bind the imported project as TM4 had it: to the studio imported from its commons,
    or personal when TM4 left it unrestricted (TM5-126). Never fails the import."""
    from tik_manager5.engine import Engine, Principal
    from tik_manager5.engine.auth import AllowAllPolicy
    from tik_manager5.engine.tm4_commons import bind_imported_project

    try:
        engine = Engine.open(
            project_root, Principal(principal), AllowAllPolicy(), metadata_root=metadata_root
        )
        return bind_imported_project(engine, importer.model.settings)
    except Exception as exc:  # noqa: BLE001 - the records are in; binding can be redone
        return f"not bound ({exc}); bind it in the hub's Settings > Studio"
