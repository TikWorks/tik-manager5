"""``tik import-tm4``: the command-line hook the ``tik`` CLI calls."""

from __future__ import annotations

import argparse
import getpass
import sys
from collections.abc import Callable
from pathlib import Path

from tik.importers.tm4.importer import TM4Importer
from tik.store.port import StorePort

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
    try:
        from tik.store.file import FileStore  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - until the file store lands
        raise SystemExit(f"the file store is not available: {exc}") from exc
    try:
        return FileStore(root=root, actor=actor)
    except TypeError:
        return FileStore(root=root)


def run_import(
    argv: list[str] | None = None,
    *,
    store_factory: Callable[[Path, str], StorePort] | None = None,
    out=None,
) -> int:
    """Run the importer from command-line arguments. Returns a process exit code.

    ``store_factory(metadata_root, actor)`` opens the target store; it defaults to
    ``tik.store.file.FileStore``. Exit codes: 0 done, 1 import finished with errors,
    2 nothing to import.
    """
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    importer = TM4Importer(args.tm4_path, args.database, commons=args.commons)
    principal = args.principal or getpass.getuser()
    root = Path(args.metadata_root) if args.metadata_root else Path(args.tm4_path) / ".tik"

    if args.dry_run:
        report = importer.plan()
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
    return 1 if any(p.severity == "error" for p in result.problems) else 0
