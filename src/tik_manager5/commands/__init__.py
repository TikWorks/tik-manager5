"""Subcommands of the ``tik`` command line.

Each public module here is one command (or a family of them) and defines::

    def register(subparsers) -> None:
        parser = subparsers.add_parser("name", help="...")
        ...
        parser.set_defaults(func=run)   # run(args) -> int exit code

``tik_manager5.cli`` discovers the modules, so adding a command means adding a module.
Modules whose names start with ``_`` are helpers and are skipped.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Iterator
from types import ModuleType

__all__ = ["command_modules"]


def command_modules() -> Iterator[ModuleType]:
    """Every command module in this package, sorted by name."""
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        if callable(getattr(module, "register", None)):
            yield module
